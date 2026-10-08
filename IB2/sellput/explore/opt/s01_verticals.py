"""S01：SPXW 垂直价差 / 铁鹰 全参数扫描（每日入场，按 1 美元风险定量）。

输出 out/s01.parquet（每个 结构×出场规则 一行，IS/OOS/ALL 指标）与 out/s01_pnl.npz（逐日 P&L，供组合）。
用法：python s01_verticals.py [workers]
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
from strat import IS_END, OOS_START, build, daily_pnl, metrics

OUT = Path(__file__).resolve().parent / "out"
SYM = "SPXW"
DTES = [(1, 1, 1), (2, 2, 2), (4, 3, 5), (7, 6, 8), (14, 12, 16), (21, 18, 24), (30, 27, 33), (45, 40, 50)]
DELTAS = [0.05, 0.10, 0.15, 0.20, 0.30]
WIDTHS = [0.005, 0.01, 0.02, 0.04]
EXITS = {"hold": {}, "tp50": {"tp": 0.5}, "tp75": {"tp": 0.75}, "tp50sl2": {"tp": 0.5, "sl": 2.0},
         "sl1": {"sl": 1.0}, "tp50t": {"tp": 0.5, "exit_dte": 7}}

_B = None


def _init():
    global _B
    _B = book(SYM, 60)


def run_cfg(cfg):
    (dte, lo, hi), side, delta, width = cfg
    spec = {"dte": dte, "lo": lo, "hi": hi}
    if side in ("put", "ic"):
        spec["put"] = (delta, width)
    if side in ("call", "ic"):
        spec["call"] = (delta, width)
    b = _B
    cal = b.dates
    per_exit = {k: [] for k in EXITS}
    for t in cal:
        legs = build(b, t, spec)
        if legs is None:
            continue
        tr = b.open(t, legs)
        if tr is None:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        for k, rule in EXITS.items():
            if k == "tp50t" and dte < 14:
                continue
            per_exit[k].append(b.realize(tr, P, **rule))
    rows, arrays = [], {}
    for k, trades in per_exit.items():
        if not trades:
            continue
        pnl, risk = daily_pnl(trades, cal)
        name = f"{side}|{dte}|{delta}|{width}|{k}"
        arrays[name] = np.stack([pnl, risk])
        row = {"name": name, "side": side, "dte": dte, "delta": delta, "width": width, "exit": k, "n": len(trades),
               "win": float(np.mean([t.total > 0 for t in trades])),
               "avg_credit_risk": float(np.mean([-t.cost0 / t.risk for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            m = metrics(pnl, risk, cal, a, z)
            row.update({f"{tag}_{kk}": v for kk, v in m.items()})
        rows.append(row)
    return rows, arrays


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else safe_workers(3.5)
    cfgs = list(itertools.product(DTES, ["put", "call", "ic"], DELTAS, WIDTHS))
    OUT.mkdir(exist_ok=True)
    t0 = time.time()
    allrows, allarr = [], {}
    with Pool(workers, initializer=_init) as pool:
        for i, (rows, arr) in enumerate(pool.imap_unordered(run_cfg, cfgs)):
            allrows += rows
            allarr.update(arr)
            if i % 20 == 0:
                print(f"{i}/{len(cfgs)} {time.time() - t0:.0f}s", flush=True)
    df = pl.DataFrame(allrows)
    df.write_parquet(OUT / "s01.parquet")
    np.savez_compressed(OUT / "s01_pnl.npz", **allarr)
    print("done", df.height, f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
