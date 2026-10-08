"""R2e: B4 base multiplier re-tune. import lib inside workers."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "r1_robust"))

import numpy as np

OUT = HERE / "out"
COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
HIST5 = ((0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))
MS = [round(1.00 + 0.02 * i, 2) for i in range(16)]
KS = [round(0.80 + 0.02 * i, 2) for i in range(26)]


def wts(m, rf=0.10):
    from lib import S
    w = {n: v * m for n, v in S.TIERS["B2"].items()}
    w["iwm_fri2"] = rf
    return w


def scale_caps(caps, k):
    return {wd: tuple(c * k for c in v) for wd, v in caps.items()}


def point(args):
    import tail
    from lib import CAL, SPOT, S, Gates, metrics, run, stream_def
    label, k, w, caps, (basis, slip, cap) = args
    d = {n: stream_def(n) for n in w}
    scen = S.tail_scen("B4")
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), scen, caps)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    sc = tuple(scen) + HIST5
    bw = {wd: tail.book_worst(done, CAL, SPOT, sym, sc, prev, weekdays={wd}) for wd in (0, 4)}
    return dict(label=label, k=k, basis=basis, slip=slip, capital=cap, cuts=int(cut),
                bw0=json.dumps([round(x, 6) for x in bw[0]]), bw4=json.dumps([round(x, 6) for x in bw[4]]), **metrics(eq))


def run_jobs(jobs, name, procs=12):
    import polars as pl
    from multiprocessing import Pool
    with Pool(procs) as pool:
        pts = pool.map(point, jobs, chunksize=2)
    df = pl.DataFrame(pts, infer_schema_length=None)
    df.write_csv(OUT / f"{name}.csv")
    return df
