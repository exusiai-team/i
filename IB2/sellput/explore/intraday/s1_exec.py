"""S1 执行核验：IWM 流 15:50 按盘中链开仓、到期日 15:50 按真实盘口处理，与 EOD 版 U 逐笔、逐档对照。

1. 逐笔（out/s1_trades.csv、out/s1_streams.csv）：现行 C80G / B4G / B4XG 与 PR #15 新三档用到的每条 IWM 流，
   同一开仓日（同一组门槛）的 EOD 成交与盘中成交：行权价是否相同、权利金、每 1 美元风险的收益。
2. 逐档（out/s1_tiers.csv）：6 档 × {EOD, 盘中} × slip {0.5, 1.0} × 本金 {$25k, $1M} × 窗口：
   FULL 2020-12-01 → 2026-09-23（与 PR #15 同一段，IWM 盘中数据之前的单仍是 EOD）、
   IWMI 2021-10-18 → 2026-09-23（IWM 周一到期挂牌后，IWM 周五 / 周一流都有分钟数据）、
   SEL 2020-12-01 → 2025-09-24、HOLD 2025-09-25 → 2026-09-23（保留段，从 $25k 重新起步）。
SPY 流在 SPY 分钟数据到齐前仍是 EOD；RUTW 补位单（IWM 挂牌前）没有分钟数据，也是 EOD。
用法：THETADATA_TIER=value python -B s1_exec.py
"""
from __future__ import annotations

import multiprocessing as mp
from datetime import date

import numpy as np
import polars as pl

import isim as I

WIN = {"FULL": (date(2020, 12, 1), date(2026, 9, 23)), "IWMI": (date(2021, 10, 18), date(2026, 9, 23)),
       "SEL": (date(2020, 12, 1), date(2025, 9, 24)), "HOLD": (date(2025, 9, 25), date(2026, 9, 23))}
CONDS = ((0.5, 25_000), (1.0, 25_000), (0.5, 1_000_000))


def cal_of(a, z):
    return [d for d in I.L.cal_long() if a <= d <= z]


def tier_job(a):
    t, mode, (slip, cap), win = a
    w, scen, caps, gates = I.tier_spec(t)
    eq, done, sym, st = I.run(w, scen, caps, slip, cap, cal_of(*WIN[win]), gates, intraday=(mode == "intraday"))
    s = I.LS.stats_of(eq)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(tier=t, mode=mode, slip=slip, capital=cap, window=win, n=len(done), **s,
                worst_day=float(r.min()) if len(r) else np.nan, worst_day_date=str(eq["date"][int(r.argmin()) + 1]) if len(r) else "",
                **st)


def trade_rows():
    lib = I.TR._lib()
    names = {}
    for t in I.TIERS6:
        for n in I.tier_spec(t)[0]:
            if lib.stream_def(n)["sym"] == "IWM":
                names.setdefault(I.stream_key(n)[1], n)
    rows = []
    for key, n in names.items():
        tr, sym = I.R3.build({n: 0.1}, 0.5, lib.Gates(basis="patched"), True)
        eod = {x.t0: x for x in I.ER.adjust(tr, sym, 0.5, I.U.EXPIRY) if x.info["stream"] == n}
        itr, _ = I.swap(tr, sym, 0.5)
        for y in itr:
            if y.info["stream"] != n or not y.exit.startswith("i_"):
                continue
            x = eod[y.t0]
            rows.append(dict(stream=n, wd=key[0], H=key[1], delta=key[2], width=key[3], t0=y.t0,
                             Ks_eod=x.legs[0].strike, Kl_eod=x.legs[1].strike, Ks_i=y.legs[0].strike, Kl_i=y.legs[1].strike,
                             credit_eod=-x.cost0, credit_i=-y.cost0, risk_eod=x.risk, risk_i=y.risk,
                             pnl_eod=x.total, pnl_i=y.total, ret_eod=x.total / x.risk, ret_i=y.total / y.risk,
                             exit_eod=x.exit, exit_i=y.exit))
    return pl.DataFrame(rows)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    tdf = trade_rows()
    tdf.write_csv(I.OUT / "s1_trades.csv")
    sdf = (tdf.group_by("stream", "wd", "H", "delta", "width")
           .agg(n=pl.len(), same_Ks=(pl.col("Ks_eod") == pl.col("Ks_i")).mean(),
                credit_eod=pl.col("credit_eod").mean(), credit_i=pl.col("credit_i").mean(),
                ret_eod=pl.col("ret_eod").mean(), ret_i=pl.col("ret_i").mean(),
                diff=(pl.col("ret_i") - pl.col("ret_eod")).mean(), diff_se=(pl.col("ret_i") - pl.col("ret_eod")).std() / pl.len().sqrt(),
                worst_eod=pl.col("ret_eod").min(), worst_i=pl.col("ret_i").min(),
                buyback_i=(pl.col("exit_i") == "i_buyback").mean())
           .sort("wd", "H", "delta", "width"))
    sdf.write_csv(I.OUT / "s1_streams.csv")
    print(sdf.with_columns(pl.col(pl.Float64).round(4)))
    jobs = [(t, m, c, w) for t in I.TIERS6 for m in ("eod", "intraday") for c in CONDS for w in WIN]
    with mp.get_context("spawn").Pool(4) as pool:
        df = pl.DataFrame(pool.map(tier_job, jobs, chunksize=1))
    df.write_csv(I.OUT / "s1_tiers.csv")
    main_ = df.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    print(main_.select("tier", "window", "mode", "n", *[pl.col(c).round(4) for c in ("cagr", "dd", "sharpe", "worst_m", "worst_day")],
                       "worst_day_date", "swapped", "kept_eod", "dropped").sort("window", "tier", "mode"))


if __name__ == "__main__":
    main()
