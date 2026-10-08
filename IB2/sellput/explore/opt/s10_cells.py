"""S10：开仓星期 × 到期（1–10 个交易日）× Δ × 宽度 × 出场 的逐笔面板（put 价差），找 1–2 周内的稳定正期望格子。

一笔 = 某天收盘开、到期为之后第 h 个交易日（必须是挂牌到期日）；出场：持有到期 / 止盈 50% / 止盈 30%。
输出 out/s10_<SYM>.parquet：每行一笔（ror = 盈亏/最大亏损，hold = 实际持有交易日）。
用法：python s10_cells.py SYM [max_dte]
"""
from __future__ import annotations

import itertools
import sys
import time
from multiprocessing import Pool

import numpy as np
import polars as pl

from books import book, safe_workers
from bt import Leg

H = [1, 2, 3, 4, 5, 6, 8, 10]
DELTAS = [0.10, 0.20, 0.30, 0.40]
WIDTHS = [0.02, 0.04, 0.08]
EXITS = {"hold": {}, "tp50": {"tp": 0.5}, "tp30": {"tp": 0.3}}
_B = None


def _init(sym, max_dte):
    global _B
    _B = book(sym, max_dte)


def run_dates(idx):
    b = _B
    out = []
    for i in idx:
        t = b.dates[i]
        day = b.by_date.get(t)
        if day is None:
            continue
        listed = set(day["expiration"].unique().to_list())
        for h in H:
            if i + h >= len(b.dates):
                break
            E = b.dates[i + h]
            if E not in listed or E not in b.settle:
                continue
            for delta, width in itertools.product(DELTAS, WIDTHS):
                s = b.by_delta(t, E, "P", -delta)
                if s is None or not np.isfinite(s["F"]) or abs(abs(s["delta"]) - delta) > 0.08:
                    continue
                l = b.by_strike(t, E, "P", s["strike"] - width * s["F"])
                if l is None or l["strike"] >= s["strike"]:
                    continue
                tr = b.open(t, [Leg(E, "P", s["strike"], -1), Leg(E, "P", l["strike"], 1)])
                if tr is None or tr.cost0 >= 0:
                    continue
                P = b.path(tr)
                if not P["dates"]:
                    continue
                for ex, rule in EXITS.items():
                    if ex != "hold" and h == 1:
                        continue
                    x = b.realize(tr, P, **rule)
                    if x.exit == "open":
                        continue
                    out.append((t, t.weekday(), h, E, delta, width, ex, x.total / x.risk, len(x.dates) - 1, -tr.cost0 / tr.risk))
    return out


def main():
    sym = sys.argv[1]
    max_dte = int(sys.argv[2]) if len(sys.argv) > 2 else (60 if sym == "SPXW" else 50)
    b = book(sym, max_dte)
    n = len(b.dates)
    del b
    w = safe_workers(3.5 if sym == "SPXW" else 1.5, cap=12)
    chunks = [list(range(k, n, w * 4)) for k in range(w * 4)]
    t0, rows = time.time(), []
    with Pool(w, initializer=_init, initargs=(sym, max_dte)) as pool:
        for r in pool.imap_unordered(run_dates, chunks):
            rows += r
    df = pl.DataFrame(rows, orient="row", schema=[("t0", pl.Date), ("wd", pl.Int8), ("h", pl.Int8), ("E", pl.Date), ("delta", pl.Float32),
                                                  ("width", pl.Float32), ("exit", pl.String), ("ror", pl.Float64), ("hold", pl.Int16), ("cr", pl.Float64)])
    df.write_parquet(f"out/s10_{sym}.parquet")
    print(sym, df.height, "trades", f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
