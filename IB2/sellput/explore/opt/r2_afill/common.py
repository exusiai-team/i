"""R2d 公共：A / A4 底 + 单一填充流（rf 0.10，追加在最后），A 自己的细网格最坏账本为上限。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path.insert(0, str(OPT / "r1_robust"))

import numpy as np

OUT = HERE / "out"
COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
WDS = (0, 4)
HIST5 = ((0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))
FILLERS = ["iwm_fri2", "iwm_fri1_w4", "iwm_mon1_w4", "iwm_mon2", "spy_fri1_w", "spy_fri5"]
BASES = ["A", "A4"]
KS = [round(0.86 + 0.02 * i, 2) for i in range(8)]
RF = 0.10


def fine_scen():
    from dominance import SCEN_FINE
    return SCEN_FINE


def base_w(base, k=1.0):
    from lib import S
    return {n: v * k for n, v in S.TIERS[base].items()}


def cand(base, filler, k):
    """(weights, defs)。filler 与底里同名（iwm_mon2）时用别名 '<name>@f'，仍是同一条流定义、排在最后。"""
    from lib import stream_def
    w = base_w(base, k)
    d = {n: stream_def(n) for n in w}
    fn = filler if filler not in w else filler + "@f"
    d[fn] = stream_def(filler)
    w[fn] = RF
    return w, d


def sym_of(d):
    return {n: v["sym"] for n, v in d.items()}


def load_caps(base):
    p = OUT / f"caps_{base}_fine.json"
    return {int(k): tuple(v) for k, v in json.loads(p.read_text()).items()}


def point(args):
    """args = (label, k, w, d, scen, caps, cond)。scen None → TAIL_SCEN（无 caps 时无关）。"""
    import tail
    from lib import CAL, SPOT, S, Gates, metrics, run
    label, k, w, d, scen, caps, (basis, slip, cap) = args
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), scen or S.TAIL_SCEN, caps)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sc = tuple(fine_scen()) + HIST5
    bw = {wd: tail.book_worst(done, CAL, SPOT, sym_of(d), sc, prev, weekdays={wd}) for wd in WDS}
    return dict(label=label, k=k, basis=basis, slip=slip, capital=cap, cuts=int(cut),
                bw0=json.dumps([round(x, 6) for x in bw[0]]), bw4=json.dumps([round(x, 6) for x in bw[4]]), **metrics(eq))


def run_jobs(jobs, name, chunk=2, procs=8):
    import polars as pl
    from multiprocessing import Pool
    with Pool(procs) as pool:
        pts = pool.map(point, jobs, chunksize=chunk)
    df = pl.DataFrame(pts, infer_schema_length=None)
    df.write_csv(OUT / f"{name}.csv")
    return df
