"""G24：周末日历 / 对角价差——卖下一交易日到期的 put（周五开 = 周一到期），买更晚到期（周二 / 周三）的 put 做保护，
短腿到期那天收盘把长腿按"中间价 − 0.5 × 半价差"卖掉。全部真实 EOD 盘口，slip 0.5，佣金每腿每次 $0.65。

跳空时长腿还剩时间价值，价值 ≥ 内在价值，所以这组的最坏亏损约等于开仓净借方（远小于同到期价差的宽度）；
问题是长腿自己的周末衰减会不会把边际吃掉。和同结构的垂直价差（0.20Δ / 宽 8%）逐笔并排比。
变体：长腿到期 = 短腿后第 1 / 2 个交易日；长腿行权价 = 短腿 / 短腿 − 1% / − 2% × F。
"""
from __future__ import annotations

import sys
from datetime import date

import numpy as np
import polars as pl

from books import book
from bt import Leg
from final import _sig
from strategy import normal_gap

P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)
seg = lambda t: "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def main(sym="IWM", wd=4):
    b = book(sym, 50)
    rows = []
    for i, t in enumerate(b.dates[:-3]):
        if t.weekday() != wd:
            continue
        s = _sig().get(t)
        if s is None or (s["vix"] or 99) > 30 or (wd == 4 and not (s["ts"] and s["ts"] < 1.0)):
            continue
        E1 = b.dates[i + 1]
        if (E1 - t).days > normal_gap(wd, 1) or E1 not in b.settle:
            continue
        day = b.by_date[t]
        listed = set(day["expiration"].unique().to_list())
        if E1 not in listed:
            continue
        sh = b.by_delta(t, E1, "P", -0.20)
        if sh is None or not np.isfinite(sh["F"]):
            continue
        K, F = sh["strike"], sh["F"]
        for lag in (1, 2):
            E2 = b.dates[i + 1 + lag] if i + 1 + lag < len(b.dates) else None
            if E2 is None or E2 not in listed:
                continue
            for off in (0.0, 0.01, 0.02):
                lg = b.by_strike(t, E2, "P", K - off * F)
                if lg is None:
                    continue
                tr = b.open(t, [Leg(E1, "P", K, -1), Leg(E2, "P", lg["strike"], 1)], risk="debit")
                if tr is None:
                    continue
                P = b.path(tr)
                if P["final"] is None:
                    continue
                x = b.realize(tr, P)
                rows.append(dict(t0=t, seg=seg(t), kind=f"日历 +{lag}天 长腿−{off:.0%}", debit=tr.cost0, pnl=x.total,
                                 move=b.settle[E1] / F - 1))
        # 对照：同到期垂直价差 0.20Δ / 宽 8%
        l8 = b.by_strike(t, E1, "P", K - 0.08 * F)
        if l8 is not None and l8["strike"] < K:
            tr = b.open(t, [Leg(E1, "P", K, -1), Leg(E1, "P", l8["strike"], 1)])
            if tr is not None and tr.cost0 < 0:
                x = b.realize(tr, b.path(tr))
                rows.append(dict(t0=t, seg=seg(t), kind="垂直 宽8%", debit=tr.risk, pnl=x.total, move=b.settle[E1] / F - 1))
    d = pl.DataFrame(rows).with_columns((pl.col("pnl") / pl.col("debit")).alias("ror"))
    d.write_parquet(f"out/g24_{sym}_{wd}.parquet")
    with pl.Config(tbl_rows=30, tbl_width_chars=220, float_precision=4):
        print(f"== {sym} 开仓星期 {wd}（最坏亏损口径：日历 = 净借方，垂直 = 最大亏损）")
        print(d.group_by("kind").agg(pl.len().alias("n"), pl.col("debit").median().alias("风险$中位"), pl.col("pnl").mean().alias("均盈$"),
                                     pl.col("ror").mean().alias("mean ror"), pl.col("ror").min().alias("最差"),
                                     *[pl.col("ror").filter(pl.col("seg") == s).mean().alias(s) for s in ("P0", "DEV", "REP")],
                                     pl.col("pnl").filter(pl.col("move") <= -0.015).mean().alias("跌≥1.5%时均盈$"),
                                     pl.col("pnl").filter(pl.col("move") >= 0.01).mean().alias("涨≥1%时均盈$")).sort("kind"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "IWM", int(sys.argv[2]) if len(sys.argv) > 2 else 4)
