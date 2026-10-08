"""R2c 公共：C 结构在 B4 / A 的细网格尾部上限下。import lib 在函数内（多进程 worker）。"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "r1_robust"))

import numpy as np

OUT = HERE / "out"
COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
WDS = (0, 4)
HIST5 = ((0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))


def fine_scen():
    from dominance import SCEN_FINE
    return SCEN_FINE


def weights(tier, k=1.0, extra=False):
    from lib import S
    w = {n: v * k for n, v in S.TIERS[tier].items()}
    if extra:
        w["iwm_fri2"] = 0.10
    return w


def defs_of(w):
    from lib import stream_def
    return {n: stream_def(n) for n in w}


def scale_caps(caps, k):
    return None if caps is None else {wd: tuple(c * k for c in v) for wd, v in caps.items()}


def point(args):
    """args = (label, k, w, scen, caps, cond) -> dict。scen/caps 缺省 None = 无预算。"""
    import tail
    from lib import CAL, SPOT, S, Gates, metrics, run
    label, k, w, scen, caps, (basis, slip, cap) = args
    d = defs_of(w)
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), scen or S.TAIL_SCEN, caps)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    fs = fine_scen()
    sc = tuple(fs) + HIST5
    bw = {wd: tail.book_worst(done, CAL, SPOT, sym, sc, prev, weekdays={wd}) for wd in WDS}
    import json
    return dict(label=label, k=k, basis=basis, slip=slip, capital=cap, cuts=int(cut),
                bw0=json.dumps([round(x, 6) for x in bw[0]]), bw4=json.dumps([round(x, 6) for x in bw[4]]),
                **metrics(eq))


def run_jobs(jobs, name, chunk=4, procs=10):
    import polars as pl
    from multiprocessing import Pool
    with Pool(procs) as pool:
        pts = pool.map(point, jobs, chunksize=chunk)
    df = pl.DataFrame(pts, infer_schema_length=None)
    df.write_csv(OUT / f"{name}.csv")
    return df
