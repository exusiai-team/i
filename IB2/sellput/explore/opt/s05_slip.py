"""S05：入围结构对成交假设的敏感性（slip = 0 中间价 / 0.5 默认 / 1.0 对手价）。一次一个 Book，避免内存翻倍。"""
from __future__ import annotations

import numpy as np
import polars as pl

from books import book
from s04_vix import EXITS as VEX, vix_book
from strat import IS_END, OOS_START, build, daily_pnl, metrics

SPX = {"put|30|0.1|0.04|tp50": ((30, 27, 33), "put", 0.10, 0.04, {"tp": 0.5}),
       "put|45|0.05|0.04|tp50t": ((45, 40, 50), "put", 0.05, 0.04, {"tp": 0.5, "exit_dte": 7}),
       "put|30|0.05|0.04|hold": ((30, 27, 33), "put", 0.05, 0.04, {})}
VIX = {"vix|call|45|0.3|0.5|tp75": ((45, 39, 52), "call", 0.3, 0.5, VEX["tp75"]),
       "vix|call|60|0.4|0.5|tp75": ((60, 53, 75), "call", 0.4, 0.5, VEX["tp75"]),
       "vix|call|90|0.3|0.1|tp50": ((90, 76, 110), "call", 0.3, 0.1, VEX["tp50"])}


def run(b, cfgs):
    rows = []
    for name, ((dte, lo, hi), side, delta, width, rule) in cfgs.items():
        spec = {"dte": dte, "lo": lo, "hi": hi, side: (delta, width)}
        trades = []
        for t in b.dates:
            legs = build(b, t, spec)
            tr = b.open(t, legs) if legs else None
            if tr is None or tr.cost0 >= 0:
                continue
            P = b.path(tr)
            if len(P["dates"]) >= 1:
                x = b.realize(tr, P, **rule)
                if x.exit != "open":
                    trades.append(x)
        pnl, risk = daily_pnl(trades, b.dates)
        r = {"name": name, "slip": b.slip, "n": len(trades)}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            m = metrics(pnl, risk, b.dates, a, z)
            r.update({f"{tag}_ann": m["ann"], f"{tag}_sharpe": m["sharpe"], f"{tag}_mdd": m["mdd"]})
        rows.append(r)
    return rows


if __name__ == "__main__":
    rows = []
    b = book("SPXW", 60)
    for s in (0.0, 0.5, 1.0):
        b.slip = s
        rows += run(b, SPX)
    del b
    v = vix_book()
    for s in (0.0, 0.5, 1.0):
        v.slip = s
        rows += run(v, VIX)
    d = pl.DataFrame(rows)
    d.write_parquet("out/s05.parquet")
    with pl.Config(tbl_rows=30, tbl_width_chars=220, float_precision=2, fmt_str_lengths=28):
        print(d.sort("name", "slip"))
