"""S04：VIX 期权垂直价差扫描（期权标的是对应到期的 VIX 期货，F 由 put-call parity 反推）。

VIX 期权按到期日早盘 SOQ 结算，免费档拿不到 → 一律在到期前 ≤2 个日历日的收盘按真实盘口平仓（settle 为空，
若某笔走到到期日还没平，会标成 open 并在汇总里计数，不能静默算进收益）。
用法：python s04_vix.py [workers]
"""
from __future__ import annotations

import itertools
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import polars as pl

from books import FEE, enriched, safe_workers
from bt import COLS, Book
from strat import IS_END, OOS_START, build, daily_pnl, metrics

OUT = Path(__file__).resolve().parent / "out"
DTES = [(14, 7, 21), (30, 22, 38), (45, 39, 52), (60, 53, 75), (90, 76, 110)]
SIDES = {"call": [0.1, 0.2, 0.3, 0.4], "put": [0.1, 0.2, 0.3]}
WIDTHS = [0.1, 0.25, 0.5]
EXITS = {"hold": {"exit_dte": 2}, "tp50": {"tp": 0.5, "exit_dte": 2}, "tp75": {"tp": 0.75, "exit_dte": 2},
         "sl1": {"sl": 1.0, "exit_dte": 2}}
_B = None


def vix_book(slip=0.5):
    return Book(enriched("VIX", 120, columns=COLS), {}, fee=FEE["VIX"], slip=slip)


def _init():
    global _B
    _B = vix_book()


def run_cfg(cfg):
    (dte, lo, hi), side, delta, width = cfg
    spec = {"dte": dte, "lo": lo, "hi": hi, side: (delta, width)}
    b, cal = _B, _B.dates
    per = {k: [] for k in EXITS}
    for t in cal:
        legs = build(b, t, spec)
        tr = b.open(t, legs) if legs else None
        if tr is None or tr.cost0 >= 0:
            continue
        P = b.path(tr)
        if len(P["dates"]) < 2:
            continue
        for k, rule in EXITS.items():
            per[k].append(b.realize(tr, P, **rule))
    rows, arrays = [], {}
    for k, trades in per.items():
        if not trades:
            continue
        n_open = sum(t.exit == "open" for t in trades)
        trades = [t for t in trades if t.exit != "open"]
        pnl, risk = daily_pnl(trades, cal)
        name = f"vix|{side}|{dte}|{delta}|{width}|{k}"
        arrays[name] = np.stack([pnl, risk])
        row = {"name": name, "side": side, "dte": dte, "delta": delta, "width": width, "exit": k, "n": len(trades),
               "n_open": n_open, "win": float(np.mean([t.total > 0 for t in trades])),
               "avg_credit_risk": float(np.mean([-t.cost0 / t.risk for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            row.update({f"{tag}_{kk}": v for kk, v in metrics(pnl, risk, cal, a, z).items()})
        rows.append(row)
    return rows, arrays


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else safe_workers(1.5)
    cfgs = [(d, s, dl, w) for d in DTES for s, ds in SIDES.items() for dl in ds for w in WIDTHS]
    t0, allrows, allarr = time.time(), [], {}
    with Pool(workers, initializer=_init) as pool:
        for rows, arr in pool.imap_unordered(run_cfg, cfgs):
            allrows += rows
            allarr.update(arr)
    pl.DataFrame(allrows).write_parquet(OUT / "s04.parquet")
    np.savez_compressed(OUT / "s04_pnl.npz", **allarr)
    print("done", len(allrows), f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
