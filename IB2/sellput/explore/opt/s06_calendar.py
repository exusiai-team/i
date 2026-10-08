"""S06：SPXW 日历价差（卖近月、买远月，同一行权价），风险 = 借方。每日入场，按 1 美元借方定量。
用法：python s06_calendar.py [workers]"""
from __future__ import annotations

import itertools, sys, time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import polars as pl

from books import book, safe_workers
from bt import Leg
from strat import IS_END, OOS_START, daily_pnl, metrics

OUT = Path(__file__).resolve().parent / "out"
FRONT = [(7, 6, 8), (14, 12, 16)]
BACK = [(30, 27, 33), (45, 40, 50), (60, 55, 60)]
DELTAS = [("P", 0.5), ("P", 0.3), ("P", 0.2), ("C", 0.3)]
EXITS = {"hold": {}, "tp25": {"tp": 0.25}, "tp50": {"tp": 0.5}, "tp25sl50": {"tp": 0.25, "sl": 0.5}}
_B = None


def _init():
    global _B
    _B = book("SPXW", 60)


def run_cfg(cfg):
    (fd, flo, fhi), (bd, blo, bhi), (right, delta) = cfg
    b, cal = _B, _B.dates
    per = {k: [] for k in EXITS}
    for t in cal:
        E1, E2 = b.expiry(t, fd, flo, fhi), b.expiry(t, bd, blo, bhi)
        if E1 is None or E2 is None or E2 <= E1:
            continue
        r = b.by_delta(t, E1, right, -delta if right == "P" else delta)
        if r is None:
            continue
        legs = [Leg(E1, right, r["strike"], -1), Leg(E2, right, r["strike"], 1)]
        tr = b.open(t, legs, risk="debit")
        if tr is None or tr.cost0 <= 0:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        for k, rule in EXITS.items():
            x = b.realize(tr, P, **rule)
            if x.exit != "open":
                per[k].append(x)
    rows, arrays = [], {}
    for k, trades in per.items():
        if not trades:
            continue
        pnl, risk = daily_pnl(trades, cal)
        name = f"cal|{right}|{delta}|{fd}|{bd}|{k}"
        arrays[name] = np.stack([pnl, risk])
        row = {"name": name, "n": len(trades), "win": float(np.mean([t.total > 0 for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            row.update({f"{tag}_{kk}": v for kk, v in metrics(pnl, risk, cal, a, z).items()})
        rows.append(row)
    return rows, arrays


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else safe_workers(3.5)
    cfgs = list(itertools.product(FRONT, BACK, DELTAS))
    t0, allrows, allarr = time.time(), [], {}
    with Pool(workers, initializer=_init) as pool:
        for rows, arr in pool.imap_unordered(run_cfg, cfgs):
            allrows += rows; allarr.update(arr)
    pl.DataFrame(allrows).write_parquet(OUT / "s06.parquet")
    np.savez_compressed(OUT / "s06_pnl.npz", **allarr)
    print("done", len(allrows), f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
