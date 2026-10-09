"""S17 执行细节：现行 R1 的 3 条 IWM 流（isig.CAND_STREAMS，13:30 开仓、门槛 union、持有 ≥ 2 天加收盘 2 倍停损）上，
固定时点、单一规则之外的开平仓细节，全部按 S3 的切分向前滚动（训练段挑、测试段看），基准 = 现行（13:30 按 slip 0.5 成交）。

  limit     挂单开仓：13:30 按当时选的两腿挂组合限价，信用 = 中价信用 − k × 半价差和（k = −0.25 比中价多要、0、0.25；现行市价约 k = 0.5），
            到 deadline（14:00 / 14:30 / 15:00 / 15:50）还没成交就按当分钟 slip 0.5 成交（fallback=x）或当天不开（fallback=s）。
            成交判定两种口径：nat = 卖出组合的对手价（短腿 bid − 长腿 ask）达到限价才成交（保守，等于只有行情走过来才成交）；
            mid = 中价信用达到限价就成交（乐观，假设做市商在中价接单）。成交后从成交分钟起按现行规则持有，所以"行情跌了才成交"的逆向选择在路径里。
            路径用 S13 的 out/paths_r1_1330_IWM.pkl。→ out/s17_limit.csv
  tranche   分批开仓：同一天把仓位平均分到几个时点（isig 面板每 10 分钟一笔、同一套选腿与停损），每笔收益 = 各批平均；
            候选集合固定一组（见 TRANCHES），按每笔平均与按日序列回撤比。→ out/s17_tranche.csv
  stream    按流分别挑平仓规则：S13 是 3 条流平均挑一条，这里每条流在训练段各挑自己的（out/s13_stream.csv）。→ out/s17_stream.csv
  partial   分批平仓：一半仓位用挂单止盈 tp_p / 定时平 tE，另一半照现行持有（每笔 = 两者平均）。→ out/s17_partial.csv
用法：THETADATA_TIER=value python -B s17_exec.py limit | tranche | stream | partial
"""
from __future__ import annotations

import pickle
import sys
from dataclasses import replace
from datetime import timedelta

import numpy as np
import polars as pl

import iq
import isig
import isim as I
import rules as R
import s3_exit as S3

KEYS = isig.CAND_STREAMS
M1330 = iq.mi_of("13:30")
KS = (-0.25, 0.0, 0.25)
DEADLINES = ("14:00", "14:30", "15:00", "15:50")
TRANCHES = {"13:30": ("13:30",), "1230/1330/1430": ("12:30", "13:30", "14:30"), "1300/1330/1400": ("13:00", "13:30", "14:00"),
            "1200-1500 每时": ("12:00", "13:00", "14:00", "15:00"), "1330/1550": ("13:30", "15:50"),
            "1200-1450 每10分": tuple(iq.hhmm(m) for m in range(iq.mi_of("12:00"), iq.mi_of("15:00"), 10))}
FOLD_SEGS = [*[(f, f"{f}tr", f) for f in S3.FOLDS], ("HOLD", "SEL", "HOLD")]


def _rule(H):
    return R.make("cs_2.0") if H >= 2 else None


def _paths():
    import s7_tiers as T
    d = pickle.loads((I.OUT / "paths_r1_1330_IWM.pkl").read_bytes())
    out = []
    for p in d["paths"]:
        key = (p["wd"], p["H"], round(p["delta"], 2), round(p["width"], 2))
        if key in KEYS and T.gate_ok(key, p["t0"], p["E"], "union"):
            out.append((key, p, d["fwd"][(p["t0"], p["E"], p["mi0"])]["F"]))
    return out


def _shift(p, F, j):
    """从路径第 j 分钟起的子路径（开仓分钟后移 j）。"""
    q = dict(p)
    for k in ("bs", "as", "bl", "al"):
        q[k] = p[k][j:]
    off = p["off"] - j
    off[0] = 0
    q["off"], q["mi0"] = off, p["mi0"] + j
    return q, F[j:]


def _fill(p, F, k, dl, how, fb):
    """(成交分钟 j, 成交成本) 或 None（不开）。成本为负 = 收信用（×100 美元，不含佣金）。"""
    c = I._ctx(p, F, 0.5)
    m, h = c["m"], c["h"]
    lim = m[0] + k * h[0]
    D = min(iq.mi_of(dl) - p["mi0"], int(p["off"][1]) - 1)
    px = m[1:D + 1] + (h[1:D + 1] if how == "nat" else 0.0)
    hit = np.where(np.isfinite(px) & (px <= lim))[0]
    if len(hit):
        return int(hit[0]) + 1, float(lim), True
    if fb == "s":
        return None
    if not (np.isfinite(m[D]) and np.isfinite(h[D])):
        return None
    return D, float(m[D] + 0.5 * h[D]), False


def _trade(p, F, rule, j, cost, _filled=None):
    q, G = _shift(p, F, j)
    y = I.to_trade(q, G, 0.5, rule)
    if y is None:
        return None
    pnl = y.pnl.copy()
    pnl[0] -= cost - y.cost0
    return replace(y, cost0=cost, risk=(p["Ks"] - p["Kl"]) * 100 + cost, pnl=pnl)


def _segstats(df, col):
    """df: t0, key, 各列每 1 美元风险收益；按段给平均与 3 流等权日序列的回撤（单位：每笔风险）。"""
    out = {}
    for s, (a, z) in S3.SEGS.items():
        g = df.filter(pl.col("t0").is_between(a, z))
        if g.height < 10:
            continue
        v = g[col].fill_null(0.0).to_numpy()
        daily = g.group_by("t0").agg(pl.col(col).fill_null(0.0).sum()).sort("t0")[col].to_numpy()
        eq = np.concatenate([[0.0], np.cumsum(daily)])
        out[s] = dict(mean=float(v.mean()), mdd=float((eq - np.maximum.accumulate(eq)).min()), n=int(g[col].is_not_null().sum()))
    return out


def _wf(df, cols, ref, label):
    """各折训练段挑每笔平均最高的列 → 测试段相对 ref 的每笔差；HOLD 用 SEL 挑。"""
    rows = []
    st = {c: _segstats(df, c) for c in cols + [ref]}
    for f, tr, te in FOLD_SEGS:
        best = max(cols, key=lambda c: st[c].get(tr, {}).get("mean", -9))
        rows.append(dict(study=label, fold=f, pick=best, tr_d=st[best][tr]["mean"] - st[ref][tr]["mean"],
                         te_d=st[best][te]["mean"] - st[ref][te]["mean"], te_mdd=st[best][te]["mdd"], ref_mdd=st[ref][te]["mdd"],
                         te_n=st[best][te]["n"], ref_n=st[ref][te]["n"]))
    return rows, st


def _report(df, cols, ref, label, name):
    rows, st = _wf(df, cols, ref, label)
    tab = pl.DataFrame([dict(policy=c, seg=s, **v) for c, d in st.items() for s, v in d.items()])
    tab.write_csv(I.OUT / f"s17_{name}.csv")
    w = pl.DataFrame(rows)
    w.write_csv(I.OUT / f"s17_{name}_wf.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    piv = (tab.filter(pl.col("seg").is_in(["SEL", "F1", "F2", "F3", "HOLD"]))
           .with_columns((pl.col("mean") * 100).round(3).alias("m%"))
           .pivot(on="seg", index="policy", values="m%").sort("SEL", descending=True))
    print(piv.head(25))
    print(w.with_columns(pl.col(pl.Float64).round(4)))
    return w


def limit():
    rows = []
    for key, p, F in _paths():
        rule = _rule(key[1])
        base = I.to_trade(p, F, 0.5, rule)
        if base is None:
            continue
        r = dict(t0=p["t0"], key=str(key), base=base.total / base.risk)
        for how in ("nat", "mid"):
            for k in KS:
                for dl in DEADLINES:
                    for fb in ("x", "s"):
                        f = _fill(p, F, k, dl, how, fb)
                        y = None if f is None else _trade(p, F, rule, *f)
                        n = f"{how}|k{k}|{dl}|{fb}"
                        r[n] = None if y is None else y.total / y.risk
                        r[n + "|filled"] = f is not None and f[2]
        rows.append(r)
    df = pl.DataFrame(rows, infer_schema_length=None)
    fr = {c: float(df[c].mean()) for c in df.columns if c.endswith("|filled")}
    df = df.drop([c for c in df.columns if c.endswith("|filled")])
    print("限价成交率（挂单在 deadline 前成交的比例）：")
    for how in ("nat", "mid"):
        print(how, {f"k{k}|{dl}": round(fr[f"{how}|k{k}|{dl}|x|filled"], 2) for k in KS for dl in DEADLINES})
    for how in ("nat", "mid"):
        cols = [c for c in df.columns if c.startswith(how + "|")]
        _report(df, cols, "base", f"limit_{how}", f"limit_{how}")


def tranche():
    d = pickle.loads((I.OUT / "sig_trades_IWM.pkl").read_bytes())
    import s7_tiers as T
    rows = {}
    for key in KEYS:
        tag = (0.5, "cs2") if key[1] >= 2 else (0.5,)
        for name, ts in TRANCHES.items():
            per = [d.get((key, iq.mi_of(t), *tag), {}) for t in ts]
            days = set.intersection(*[set(x) for x in per]) if per else set()
            for t0 in days:
                ys = [x[t0][0] for x in per]
                if not T.gate_ok(key, t0, ys[0].legs[0].exp, "union"):
                    continue
                rows.setdefault((t0, str(key)), {})[name] = float(np.mean([y.total / y.risk for y in ys]))
    df = pl.DataFrame([dict(t0=a, key=b, **v) for (a, b), v in rows.items()]).drop_nulls()
    cols = [c for c in TRANCHES if c != "13:30"]
    _report(df, cols, "13:30", "tranche", "tranche")


def stream():
    df = pl.read_csv(I.OUT / "s13_stream.csv").filter(pl.col("slip") == 0.5)
    k = ["wd", "H", "delta", "width", "seg"]
    base = df.filter(pl.col("family") == "base").select(*k, b_mean="mean", b_mdd="mdd")
    d = df.filter(pl.col("family") != "base").join(base, on=k).with_columns(d_mean=pl.col("mean") - pl.col("b_mean"),
                                                                            d_mdd=pl.col("mdd") - pl.col("b_mdd"))
    rows = []
    for key in KEYS:
        g = d.filter((pl.col("wd") == key[0]) & (pl.col("H") == key[1]) & (pl.col("delta") == key[2]) & (pl.col("width") == key[3]))
        for f, tr, te in FOLD_SEGS:
            gt = g.filter(pl.col("seg") == tr).sort("d_mean", descending=True)
            if gt.is_empty():                 # 训练段不足 10 笔（如周五→周二流 2023-11 前）
                continue
            b = gt.row(0, named=True)
            t = g.filter((pl.col("seg") == te) & (pl.col("rule") == b["rule"])).row(0, named=True)
            rows.append(dict(stream=str(key), fold=f, pick=b["rule"], tr_d=b["d_mean"], te_d=t["d_mean"], te_d_mdd=t["d_mdd"]))
    w = pl.DataFrame(rows)
    w.write_csv(I.OUT / "s17_stream.csv")
    pl.Config.set_tbl_rows(50); pl.Config.set_tbl_width_chars(200)
    print(w.with_columns(pl.col(pl.Float64).round(4)))
    print(w.filter(pl.col("fold") != "HOLD").select((pl.col("te_d") > 0).sum().alias("测试段变好"), pl.len(), pl.col("te_d").mean()))


def partial():
    rules = ["tp_0.5", "tp_0.7", "tp_0.8", "tp_0.9", "tE_1200", "tE_1400", "tE_1500"]
    rows = []
    for key, p, F in _paths():
        r0 = _rule(key[1])
        base = I.to_trade(p, F, 0.5, r0)
        if base is None:
            continue
        r = dict(t0=p["t0"], key=str(key), base=base.total / base.risk)
        for rn in rules:
            y = I.to_trade(p, F, 0.5, R.make(rn if key[1] < 2 else f"{rn}+cs_2.0"))
            if y is not None:
                r[f"half_{rn}"] = 0.5 * r["base"] + 0.5 * y.total / y.risk
        rows.append(r)
    df = pl.DataFrame(rows).drop_nulls()
    _report(df, [c for c in df.columns if c.startswith("half_")], "base", "partial", "partial")


if __name__ == "__main__":
    {"limit": limit, "tranche": tranche, "stream": stream, "partial": partial}[sys.argv[1]]()
