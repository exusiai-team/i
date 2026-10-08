"""S01b：核心 SPX put 价差细扫——把宽度推到 S01 网格边界之外（4% 以上），期限加 21/55 天。"""
from __future__ import annotations
import itertools, sys, time
from multiprocessing import Pool
import numpy as np, polars as pl
from books import book, safe_workers
from strat import IS_END, OOS_START, build, daily_pnl, metrics
DTES = [(21, 18, 24), (30, 27, 33), (45, 40, 50), (55, 52, 60)]
DELTAS = [0.05, 0.08, 0.10, 0.12, 0.15, 0.20]
WIDTHS = [0.03, 0.04, 0.06, 0.08, 0.12]
EXITS = {"hold": {}, "tp50": {"tp": 0.5}, "tp65": {"tp": 0.65}, "tp50t7": {"tp": 0.5, "exit_dte": 7}, "tp50t14": {"tp": 0.5, "exit_dte": 14}}
_B = None
def _init():
    global _B
    _B = book("SPXW", 60)
def run_cfg(cfg):
    (dte, lo, hi), delta, width = cfg
    b, cal = _B, _B.dates
    spec = {"dte": dte, "lo": lo, "hi": hi, "put": (delta, width)}
    per = {k: [] for k in EXITS}
    for t in cal:
        legs = build(b, t, spec); tr = b.open(t, legs) if legs else None
        if tr is None: continue
        P = b.path(tr)
        if not P["dates"]: continue
        for k, rule in EXITS.items():
            if k.startswith("tp50t") and dte - int(k[5:]) < 10: continue
            per[k].append(b.realize(tr, P, **rule))
    rows = {}
    out = []
    for k, trades in per.items():
        if not trades: continue
        pnl, risk = daily_pnl(trades, cal)
        name = f"put|{dte}|{delta}|{width}|{k}"
        rows[name] = np.stack([pnl, risk])
        r = {"name": name, "dte": dte, "delta": delta, "width": width, "exit": k, "n": len(trades),
             "cr": float(np.mean([-t.cost0 / t.risk for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            r.update({f"{tag}_{kk}": v for kk, v in metrics(pnl, risk, cal, a, z).items()})
        out.append(r)
    return out, rows
if __name__ == "__main__":
    cfgs = list(itertools.product(DTES, DELTAS, WIDTHS))
    t0, rows, arr = time.time(), [], {}
    with Pool(safe_workers(3.5), initializer=_init) as pool:
        for r, a in pool.imap_unordered(run_cfg, cfgs):
            rows += r; arr.update(a)
    pl.DataFrame(rows).write_parquet("out/s01b.parquet"); np.savez_compressed("out/s01b_pnl.npz", **arr)
    print("done", len(rows), f"{time.time()-t0:.0f}s")
