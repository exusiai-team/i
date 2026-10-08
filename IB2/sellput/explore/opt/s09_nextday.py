"""S09：SPXW“下一个交易日到期”的 put / call 价差，按开仓星期几分开看（周五开 = 周一到期，吃周末衰减）。

每个交易日收盘开 1 笔，到期 = 之后第一个挂牌到期日且必须是下一交易日；按到期结算价（SPX 收盘）结算。
ror = 盈亏 / 最大亏损（含 slip 与佣金）。g = E[ln(1 + L·ror)]（L = 单笔最大亏损占权益比例）。
段：P0 2023-06→2023-12 / DEV 2024-01→2025-06 / REP 2025-07→（与 sellput/README.md 的切法接近，REP 即本研究的 OOS）。
"""
from __future__ import annotations

import itertools
from datetime import date

import numpy as np
import polars as pl

from books import book
from bt import Leg

DELTAS = [0.05, 0.10, 0.15, 0.20, 0.30, 0.40]
WIDTHS = [0.005, 0.01, 0.02, 0.04, 0.08]
SEG = [("P0", date(2023, 6, 1), date(2023, 12, 31)), ("DEV", date(2024, 1, 1), date(2025, 6, 30)), ("REP", date(2025, 7, 1), date(2030, 1, 1))]


def next_expiry(b, t):
    i = b.di[t]
    if i + 1 >= len(b.dates):
        return None
    nxt = b.dates[i + 1]
    day = b.by_date.get(t)
    return nxt if day is not None and (day["expiration"] == nxt).any() else None


def main():
    b = book("SPXW", 60)
    rows = []
    for t in b.dates:
        E = next_expiry(b, t)
        if E is None or E not in b.settle:
            continue
        for right, delta, width in itertools.product(("P", "C"), DELTAS, WIDTHS):
            s = b.by_delta(t, E, right, -delta if right == "P" else delta)
            if s is None or not np.isfinite(s["F"]):
                continue
            k = s["strike"] - width * s["F"] if right == "P" else s["strike"] + width * s["F"]
            l = b.by_strike(t, E, right, k)
            if l is None or l["strike"] == s["strike"]:
                continue
            tr = b.open(t, [Leg(E, right, s["strike"], -1), Leg(E, right, l["strike"], 1)])
            if tr is None or tr.cost0 >= 0:
                continue
            x = b.run(tr)
            rows.append({"t0": t, "E": E, "wd": t.weekday(), "gap": (E - t).days, "right": right, "delta": delta, "width": width,
                         "ror": x.total / x.risk, "cr": -tr.cost0 / tr.risk, "otm": abs(1 - s["strike"] / s["F"])})
    d = pl.DataFrame(rows)
    d.write_parquet("out/s09.parquet")
    print(d.height, "trades")


if __name__ == "__main__":
    main()
