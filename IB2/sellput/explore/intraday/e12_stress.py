"""E12：在场仓位的"跳空 + IV 上升"重估，对照现行尾部口径的"到期内在价值"（issue #41 记录 15）。

现行尾部（u_readme.book_worst、s26.tail_is）：开仓日收盘后，IWM / SPY 同跌 d，在场仓位按**到期内在价值**算亏损 ÷ 前一日权益。
它没有剩余时间价值，也没有 IV 上升：对短腿接近平值、还有好几天才到期的仓位（SPY 周四流 Δ0.40 持有 6 天），
跌 3% 后短腿刚好在价内附近，到期内在价值低估了此刻要付的平仓价。VS15 去掉价格停损（2026-10-10）后，这类仓位持有得更久，更需要看。

重估：同一批日子（IS 内周一 / 周四 / 周五有新开仓的收盘，同 book_worst），在场每条腿用当天 EOD 链（data.load，enrich 的 iv）的 IV，
  下一交易日开盘跳空：F' = F × (1 − d)，σ' = σ + k × d（平行上移，不加偏斜变陡），T' = 到期日 − 下一交易日（日历日，最少 0.25 天），
  Black-76 估价差的平仓价（中间价，不加滑点）。缺 IV 的腿（买价为 0 的远价外长腿）用同到期最近一档有 IV 的行权价。
  k：2000 年起 SPY 日跌 d 时 VIX 的变化（点 / 100）÷ d，中位数约 1.1–1.5、90 分位约 2；取 k = 1.25（中位）与 2.0（压力）两档。
档：VS15（新出场，经 exits.hook）、VS15_old（同档、旧出场）、V15、V2、VS1。$1M、slip 0.5，IS 段从本金起步（同 s26.tail_is 的窗口）。
输出 out/e12_stress.csv：每档、每个 d、每个 k 的最坏值，与同一批日子的到期内在价值最坏值。只报不判。
用法（intraday 目录）：THETADATA_TIER=value python -B e12_stress.py
"""
from __future__ import annotations

import os
import sys
from datetime import timedelta

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402
from scipy.special import ndtr  # noqa: E402

import exits  # noqa: E402
import isim as I  # noqa: E402

sys.path.insert(0, str(I.C.HERE.parent / "opt"))
import data  # noqa: E402
from chain import enrich  # noqa: E402

W, LS, U = I.C.W, A.LS, A.U
CAP = float(os.environ.get("E12_CAP", 1_000_000))
A.CAP = CAP
DROPS = (0.03, 0.05, 0.08, 0.12)
KS = (0.0, 1.25, 2.0)
TIERS = ("VS15", "VS15_old", "V15", "V2", "VS1")
_month = {}


def chain_iv(sym, t):
    """sym 在 t 收盘的 put 链：{expiration: (strikes 升序, iv, F, df)}，按月读、按日切（读过的留在进程里）。"""
    key = (sym, t.year, t.month)
    if key not in _month:
        a = t.replace(day=1)
        z = (a + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        d = enrich(data.load(sym, 50, start=a, end=z))           # 远期要用 call / put 平价，整条链一起 enrich
        d = d.filter(pl.col("right") == "P").select("date", "expiration", "strike", "iv", "F", "df")
        _month[key] = d.partition_by("date", as_dict=True)
        if len(_month) > 6:
            _month.pop(next(iter(_month)))
    g = _month[key].get((t,))
    if g is None:
        return {}
    out = {}
    for (e,), x in g.sort("strike").partition_by("expiration", as_dict=True).items():
        out[e] = (x["strike"].to_numpy(), x["iv"].to_numpy(), float(x["F"].drop_nulls().median()) if x["F"].drop_nulls().len() else np.nan,
                  float(x["df"][0]))
    return out


def iv_of(ks, iv, k):
    ok = np.isfinite(iv) & (iv > 0)
    if not ok.any():
        return np.nan
    j = np.argmin(np.abs(np.where(ok, ks, np.inf) - k))
    return float(iv[j])


def put76(F, K, T, s, df):
    v = s * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * v * v) / v
    return df * (K * ndtr(-(d1 - v)) - F * ndtr(-d1))


def run(tier):
    """VS15_old：先把成交表恢复原表，再用原 cur_spec（不经 hook）跑 VS15，即旧出场。"""
    t_ = "VS15" if tier == "VS15_old" else tier
    if tier == "VS15_old":
        exits.apply(None)
        w, scen, caps, gates = ORIG(t_)
    else:
        w, scen, caps, gates = LS["cur_spec"](t_)
    cal = LS["cal_of"](W.S0, W.IS_END)
    eq, done, sym = U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(t_), cap_scale=U.cap_scale(t_))
    v = eq["equity"].to_numpy() * CAP
    prev = dict(zip(cal, np.concatenate([[CAP], v[:-1]])))
    return done, cal, sym, prev


def stress(done, cal, sym, prev):
    spot = U.spot()
    nxt = dict(zip(cal[:-1], cal[1:]))
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    live = []
    worst = {}
    days = []
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t not in by:
            continue
        live += by[t]
        if t.weekday() not in (0, 3, 4) or t not in nxt:
            continue
        t1 = nxt[t]
        intr = {d: 0.0 for d in DROPS}
        mtm = {(d, k): 0.0 for d in DROPS for k in KS}
        miss = 0
        for tr, u in live:
            s = sym[tr.info["stream"]]
            legs = [(l.strike, l.qty) for l in tr.legs]
            E = tr.legs[0].exp
            base = spot[s][t]
            for d in DROPS:
                intr[d] += u * 100.0 * sum(q * max(k - base * (1 - d), 0.0) for k, q in legs)
            ch = chain_iv(s, t).get(E)
            if ch is None or not np.isfinite(ch[2]):
                miss += 1
                for d in DROPS:
                    for k in KS:
                        mtm[(d, k)] += u * 100.0 * sum(q * max(kk - base * (1 - d), 0.0) for kk, q in legs)
                continue
            ks, iv, F, df = ch
            T1 = max((E - t1).days, 0.25) / 365
            for d in DROPS:
                for k in KS:
                    val = sum(q * put76(F * (1 - d), kk, T1, iv_of(ks, iv, kk) + k * d, df) for kk, q in legs)
                    mtm[(d, k)] += u * 100.0 * val
        days.append(dict(date=t, n=len(live), miss=miss, **{f"intr_{d}": intr[d] / prev[t] for d in DROPS},
                         **{f"mtm_{d}_{k}": mtm[(d, k)] / prev[t] for d in DROPS for k in KS}))
    return pl.DataFrame(days)


if __name__ == "__main__":
    ORIG = exits.original(LS)        # e1_account 导入 s15_lbasis 时已挂过 hook：取包装里的原版 cur_spec
    exits.hook(LS)
    rows, per_day = [], []
    for tier in TIERS:
        done, cal, sym, prev = run(tier)
        d = stress(done, cal, sym, prev).with_columns(tier=pl.lit(tier))
        per_day.append(d)
        for dr in DROPS:
            row = dict(tier=tier, drop=dr, days=d.height, miss_legs=int(d["miss"].sum()), intrinsic=float(d[f"intr_{dr}"].min()))
            for k in KS:
                row[f"mtm_k{k}"] = float(d[f"mtm_{dr}_{k}"].min())
                row[f"date_k{k}"] = d.sort(f"mtm_{dr}_{k}")["date"][0]
            rows.append(row)
            print({k_: (round(v, 4) if isinstance(v, float) else v) for k_, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    sfx = "_1m" if CAP >= 1e6 else ""
    df.write_csv(I.OUT / f"e12_stress{sfx}.csv")
    pl.concat(per_day, how="diagonal").write_csv(I.OUT / f"e12_stress_days{sfx}.csv")
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.with_columns(pl.col(pl.Float64).round(4)))
