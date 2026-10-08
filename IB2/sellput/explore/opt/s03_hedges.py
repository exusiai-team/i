"""S03：SPXW 买方尾部对冲腿（单买虚值 put / put 借方价差），每日入场、按 1 美元借方定量，输出逐日 P&L 供组合。

用法：python s03_hedges.py [workers]  →  out/s03.parquet, out/s03_pnl.npz
"""
from __future__ import annotations

import itertools
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import polars as pl

from books import book, safe_workers
from bt import Leg
from strat import IS_END, OOS_START, daily_pnl, metrics

OUT = Path(__file__).resolve().parent / "out"
DTES = [(14, 12, 16), (30, 27, 33), (45, 40, 50), (60, 55, 60)]
DELTAS = [0.02, 0.05, 0.10, 0.20]
KINDS = ["long", "debit50"]          # debit50：买 delta 腿，卖更虚 50% 距离处的腿
EXITS = {"hold": {}, "tp3x": {"tp": 2.0}, "tp5x": {"tp": 4.0}, "roll21": {"exit_dte": 21}, "roll21tp3x": {"tp": 2.0, "exit_dte": 21}}
_B = None


def _init():
    global _B
    _B = book("SPXW", 60)


def run_cfg(cfg):
    (dte, lo, hi), delta, kind = cfg
    b, cal = _B, _B.dates
    per = {k: [] for k in EXITS}
    for t in cal:
        E = b.expiry(t, dte, lo, hi)
        if E is None:
            continue
        r = b.by_delta(t, E, "P", -delta)
        if r is None:
            continue
        legs = [Leg(E, "P", r["strike"], 1)]
        if kind == "debit50":
            k2 = r["strike"] - 0.5 * (r["F"] - r["strike"])
            r2 = b.by_strike(t, E, "P", k2)
            if r2 is None or r2["strike"] >= r["strike"]:
                continue
            legs.append(Leg(E, "P", r2["strike"], -1))
        tr = b.open(t, legs)
        if tr is None or tr.cost0 <= 0:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        for k, rule in EXITS.items():
            if k.startswith("roll21") and dte < 30:
                continue
            per[k].append(b.realize(tr, P, **rule))
    rows, arrays = [], {}
    for k, trades in per.items():
        if not trades:
            continue
        pnl, risk = daily_pnl(trades, cal)
        name = f"hedge|{kind}|{dte}|{delta}|{k}"
        arrays[name] = np.stack([pnl, risk])
        row = {"name": name, "kind": kind, "dte": dte, "delta": delta, "exit": k, "n": len(trades),
               "win": float(np.mean([t.total > 0 for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            row.update({f"{tag}_{kk}": v for kk, v in metrics(pnl, risk, cal, a, z).items()})
        rows.append(row)
    return rows, arrays


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else safe_workers(3.5)
    cfgs = list(itertools.product(DTES, DELTAS, KINDS))
    t0, allrows, allarr = time.time(), [], {}
    with Pool(workers, initializer=_init) as pool:
        for rows, arr in pool.imap_unordered(run_cfg, cfgs):
            allrows += rows
            allarr.update(arr)
    pl.DataFrame(allrows).write_parquet(OUT / "s03.parquet")
    np.savez_compressed(OUT / "s03_pnl.npz", **allarr)
    print("done", len(allrows), f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
