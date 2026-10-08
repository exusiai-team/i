"""历史上真的出现过让 B4 / 去上限放大档爆仓的跌幅吗？

按 B4 的持仓窗口统计 (IWM, SPY) 同窗口收盘到收盘的联合跌幅（到期按收盘结算，所以用收盘）：
  fri→mon（周五开、下一交易日到期，iwm_fri1 / iwm_fri1_w4 / spy_fri1_w）、fri→tue（iwm_fri2）、
  mon→tue（iwm_mon1*）、mon→wed（iwm_mon2）、thu→+6（spy_thu6，只 SPY）、fri→+5（spy_fri5，只 SPY）。
只统计 B4 会开仓的日子：开仓日收盘 VIX ≤ 30；周五另要 VIX / VIX3M < 1（VIX3M 2006-07 起才有；之前的周五分开报告）；
中间夹休市的长间隔不做（同 strategy.normal_gap）。
数据：本地 yfinance 日线。1990 年起用 ^RUT / ^GSPC 指数，2000-05 起另用 IWM / SPY 复核。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl

YF = Path(__file__).resolve().parents[4] / "data" / "yf"
OUT = Path(__file__).resolve().parent


def load(t):
    return pl.read_parquet(YF / f"{t}.parquet").select("date", pl.col("close").alias(t))


def windows(small: str, big: str) -> pl.DataFrame:
    d = load(small).join(load(big), on="date").join(load("_VIX"), on="date").join(load("_VIX3M"), on="date", how="left").sort("date")
    dates, a, b = d["date"].to_list(), d[small].to_numpy(), d[big].to_numpy()
    vix, v3 = d["_VIX"].to_numpy(), d["_VIX3M"].to_numpy()
    rows = []
    for i, t in enumerate(dates):
        wd = t.weekday()
        for name, need_wd, h in (("fri_mon", 4, 1), ("fri_tue", 4, 2), ("mon_tue", 0, 1), ("mon_wed", 0, 2),
                                 ("thu_6", 3, 6), ("fri_5", 4, 5)):
            if wd != need_wd or i + h >= len(dates):
                continue
            gap = h + 2 * ((wd + h) // 5)
            if (dates[i + h] - t).days != gap:          # 夹休市的长间隔不开
                continue
            if not vix[i] <= 30:
                continue
            ts = vix[i] / v3[i] if v3[i] == v3[i] else np.nan
            if wd == 4 and ts == ts and ts >= 1:
                continue
            rows.append(dict(window=name, t0=t, small=a[i + h] / a[i] - 1, big=b[i + h] / b[i] - 1,
                             vix=float(vix[i]), ts_known=ts == ts))
    return pl.DataFrame(rows)


def main():
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_width_chars(200)
    for small, big, label in (("_RUT", "_GSPC", "RUT/SPX 1990+"), ("IWM", "SPY", "IWM/SPY 2000+")):
        w = windows(small, big)
        w.write_csv(OUT / f"history_{small.strip('_')}.csv")
        print(f"=== {label}: gated entries per window")
        print(w.group_by("window", "ts_known").agg(
            pl.len().alias("n"), (pl.col("small") * 100).min().round(2).alias("worst_small%"),
            (pl.col("big") * 100).min().round(2).alias("worst_big%"),
            (pl.col("small") <= -0.03).sum().alias("small<=-3%"), (pl.col("small") <= -0.047).sum().alias("small<=-4.7%"),
            (pl.col("small") <= -0.06).sum().alias("small<=-6%"),
            ((pl.col("small") <= -0.06) & (pl.col("big") <= -0.04)).sum().alias("joint -6/-4"),
            (pl.col("big") <= -0.04).sum().alias("big<=-4%")).sort("window", "ts_known"))
        print(f"--- {label}: 10 worst gated windows by small-cap drop")
        print(w.sort("small").head(10).with_columns((pl.col("small") * 100).round(2), (pl.col("big") * 100).round(2)))


if __name__ == "__main__":
    main()
