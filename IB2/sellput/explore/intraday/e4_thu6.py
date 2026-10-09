"""E4：SPY 周四流（现行 VS15 的 spy_thu6_d40_w16：周四 15:50 开、第 6 个交易日到期、Δ0.40、宽 16%、收盘止盈 30% + 收盘 2 倍停损）
为什么在 2022-08 → 10 月连亏，以及 Δ × 宽 × 平仓规则能不能改好（issue #41 探索轮，交接优先级 a / b）。

只用真实 SPY 1 分钟 NBBO（iq 缓存，2020-01 起），开仓、盯市、平仓与 L 同一套记账（isim.to_trade），门槛 union（s7_tiers.gate_ok）。
  paths  每个周四 15:50 按当时的链选腿，DS × WS 各一条路径（逐分钟两腿盘口 + 平价远期）→ out/e4_paths.pkl（不入库，可重建）
  run    每格 × 平仓规则 → 逐笔 out/e4_trades.csv（rr = 每张总盈亏 / 每张最大亏损，ret = 持有期 SPY 涨跌）、分格 out/e4_cell.csv、
         现行格 2022-07 → 11 月逐笔路径诊断 out/e4_2022.csv
平仓规则（都带收盘止盈 30%，同现行流）：
  cs_k    收盘停损（现行 k = 2）：到期前某个 16:00 按平仓价亏损 ≥ k × 权利金就平
  none    不停损，持有到期
  sl_2.0  盘中停损：任一分钟亏损 ≥ 2 × 权利金（连续 2 分钟确认，rules.sl）
  uc_z    收盘触价：到期前某个 16:00 平价远期 F ≤ 短腿 × (1 + z) 就平（"跌到短腿"，与剩余期限无关的停损口径）
用法（intraday 目录，先 IQ_PROCS=1 iq.py prep SPY）：THETADATA_TIER=value python -B e4_thu6.py paths [进程数] | run
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from datetime import date

import numpy as np
import polars as pl

import ipaths as P
import iq
import isim as I
import rules as R

W = I.C.W
OUTP = I.OUT / "e4_paths.pkl"
MI = iq.mi_of("15:50")
WD, H = 3, 6
DS = (0.20, 0.25, 0.30, 0.40)
WS = (0.04, 0.08, 0.16)
CUR = (0.40, 0.16)


def calendar() -> list:
    return [t for t in iq.data.yf_daily("^GSPC")["date"].to_list() if t >= date(2020, 1, 1)]


def _job(idx):
    P.SYM = "SPY"
    cal = calendar()
    days = P.Days(n=12)
    ps_all, fw = [], {}
    for i in idx:
        ps, f = P.one(days, cal, i, WD, H, MI, [(d, w) for d in DS for w in WS])
        if f is not None and ps:
            ps_all += ps
            fw[f["t0"]] = f["F"]
    return ps_all, fw


def build():
    P.SYM = "SPY"
    cal = calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob("SPY_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() == WD and f"{t:%Y%m}" in have]
    t0, paths, fwd = time.time(), [], {}
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 2) as pool:
        for k, (ps, fw) in enumerate(pool.imap_unordered(_job, [idx[k:k + 6] for k in range(0, len(idx), 6)])):
            paths += ps
            fwd |= fw
            if k % 10 == 0:
                print(f"{k + 1} 组，{len(paths)} 条路径，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(dict(paths=paths, fwd=fwd), protocol=5))
    print(f"写出 {OUTP.name}：{len(paths)} 条路径，{len(fwd)} 个开仓日，{time.time() - t0:.0f}s")


def uc(z):
    def f(c):
        off = c["p"]["off"]
        for k in range(1, c["p"]["H"]):
            i = int(off[k + 1]) - 1
            if np.isfinite(c["F"][i]) and c["F"][i] <= c["p"]["Ks"] * (1 + z):
                return i
        return None
    return f


def rule_of(name):
    tp = R.make("ct_0.3")
    if name == "none":
        return tp
    other = uc(float(name[3:])) if name.startswith("uc_") else R.make(name)

    def f(c):
        ks = [k for k in (tp(c), other(c)) if k is not None]
        return min(ks) if ks else None
    return f


RULES = ("cs_2.0", "none", "cs_1.5", "cs_3.0", "sl_2.0", "uc_0.0", "uc_0.01")


def hm(off, ix):
    """路径下标 → 美东 HH:MM（开仓日从 15:50 起）。"""
    k = int(np.searchsorted(off, ix, "right")) - 1
    return iq.hhmm(int(ix - off[k]) + (MI if k == 0 else 0))


def seg_of(t):
    return "IS" if W.S0 <= t <= W.IS_END else "OOS" if W.OOS[0] <= t <= W.OOS[1] else "FWD" if W.FWD_START <= t <= W.LAST_OPEN else "PRE"


def run():
    import s7_tiers as T
    d = pickle.loads(OUTP.read_bytes())
    fwd = d["fwd"]
    rows, diag = [], []
    rules = {n: rule_of(n) for n in RULES}
    for p in d["paths"]:
        key = (WD, H, round(p["delta"], 2), round(p["width"], 2))
        if not T.gate_ok(key, p["t0"], p["E"], "union"):
            continue
        F = fwd[p["t0"]]
        for rn, rl in rules.items():
            y = I.to_trade(p, F, 0.5, rl)
            if y is None:
                continue
            ix = y.info.get("ix")
            ndays = len(y.dates)
            rows.append(dict(t0=p["t0"], seg=seg_of(p["t0"]), delta=key[2], width=key[3], rule=rn, rr=y.total / y.risk,
                             cr=-y.cost0 / y.risk, lossx=y.total / -y.cost0, exit=y.exit, held=ndays,
                             ret=p["S"] / p["F0"] - 1, otm=1 - p["Ks"] / p["F0"]))
            if rn == "cs_2.0" and (key[2], key[3]) == CUR and date(2022, 7, 1) <= p["t0"] <= date(2022, 11, 30):
                off = p["off"]
                closes = [float(F[int(off[k + 1]) - 1]) for k in range(H)]
                c = I._ctx(p, F, 0.5)
                diag.append(dict(t0=p["t0"], E=p["E"], F0=p["F0"], Ks=p["Ks"], Kl=p["Kl"], otm=1 - p["Ks"] / p["F0"],
                                 credit=-c["cost0"], risk=y.risk, rr=y.total / y.risk, lossx=y.total / -y.cost0, exit=y.exit,
                                 exit_day=ndays, exit_min=None if ix is None else hm(off, ix),
                                 min_F_pct=float(np.nanmin(F) / p["F0"] - 1), S_E_pct=p["S"] / p["F0"] - 1,
                                 **{f"c{k}": closes[k] / p["F0"] - 1 for k in range(H)},
                                 loss_at_stop=None if ix is None else float((c["close"][ix] - c["cost0"]) / c["credit"]),
                                 worst_close_loss=float(np.nanmin([(c["close"][int(off[k + 1]) - 1] - c["cost0"]) / c["credit"]
                                                                   for k in range(1, H)]))))
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "e4_trades.csv")
    pl.DataFrame(diag).sort("t0").write_csv(I.OUT / "e4_2022.csv")
    return df


def cells(df):
    def agg(g):
        return g.agg(n=pl.len(), rr=pl.col("rr").mean(), se=pl.col("rr").std() / pl.len().sqrt(), loss=(pl.col("rr") < 0).mean(),
                     p05=pl.col("rr").quantile(0.05), worst=pl.col("rr").min(), cr=pl.col("cr").mean(), held=pl.col("held").mean())
    out = agg(df.filter(pl.col("seg").is_in(["IS", "OOS"])).group_by("delta", "width", "rule", "seg"))
    h2 = agg(df.filter((pl.col("t0") >= date(2022, 7, 1)) & (pl.col("t0") <= date(2022, 11, 30)))
             .group_by("delta", "width", "rule")).with_columns(seg=pl.lit("2022H2"))
    # 方向性：rr ~ ret（持有期 SPY 涨跌），截距 = 不靠方向的部分；只用 IS
    beta = []
    for (d, w, r), g in df.filter(pl.col("seg") == "IS").group_by("delta", "width", "rule"):
        X = np.column_stack([np.ones(g.height), g["ret"].to_numpy() - g["ret"].mean()])
        b = np.linalg.lstsq(X, g["rr"].to_numpy(), rcond=None)[0]
        e = g["rr"].to_numpy() - X @ b
        r2 = 1 - (e @ e) / ((g["rr"] - g["rr"].mean()) ** 2).sum()
        beta.append(dict(delta=d, width=w, rule=r, b_ret=b[1], r2_ret=r2, mean_ret=g["ret"].mean()))
    out = pl.concat([out, h2.select(out.columns)]).join(pl.DataFrame(beta), on=["delta", "width", "rule"], how="left")
    return out.sort("seg", "delta", "width", "rule")


if __name__ == "__main__":
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    if sys.argv[1] == "paths":
        build()
    else:
        df = run()
        c = cells(df)
        c.write_csv(I.OUT / "e4_cell.csv")
        print(c.with_columns(pl.col(pl.Float64).round(4)))
        print(pl.read_csv(I.OUT / "e4_2022.csv").with_columns(pl.col(pl.Float64).round(4)))
