"""R2 公共：12 条件、T 档上限、家族评估。import lib 在函数内（多进程 worker）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r1_robust"))

import numpy as np

COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
WDS = (0, 4)
OUT = Path(__file__).resolve().parent / "out"


def defs_w(tier, k=1.0, extra=False):
    from lib import S, stream_def
    if tier == "B4":
        w = dict(S.TIERS["B4"])
    else:
        w = dict(S.TIERS[tier])
    w = {n: v * k for n, v in w.items()}
    if extra:
        w["iwm_fri2"] = 0.10
    return {n: stream_def(n) for n in w}, w


def scale_c(caps, k):
    return None if caps is None else {wd: tuple(c * k for c in v) for wd, v in caps.items()}


def worst_book(args):
    """T 档（k=1，无预算）在一个条件下周一/周五账本最坏值。"""
    import tail
    from lib import CAL, SPOT, S, Gates, run
    tier, (basis, slip, cap) = args
    d, w = defs_w(tier)
    eq, done, _ = run(d, w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, None)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    return {wd: tail.book_worst(done, CAL, SPOT, sym, S.TAIL_SCEN, prev, weekdays={wd}) for wd in WDS}


def caps_from(ws):
    return {wd: tuple(float(np.floor(-min(x[wd][j] for x in ws) * 1e4) / 1e4 + 1e-4) for j in range(len(ws[0][wd]))) for wd in WDS}


def point(args):
    """args = (label, tier, k, extra, caps, capk, cond) -> dict。"""
    import tail
    from lib import CAL, SPOT, S, Gates, metrics, run
    label, tier, k, extra, caps, capk, (basis, slip, cap) = args
    d, w = defs_w(tier, k, extra)
    c = scale_c(caps, capk)
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, c)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    bw = {wd: tail.book_worst(done, CAL, SPOT, sym, S.TAIL_SCEN, prev, weekdays={wd}) for wd in WDS}
    return dict(label=label, tier=tier, k=k, extra=extra, basis=basis, slip=slip, capital=cap, cuts=int(cut),
                bw0=min(bw[0]), bw4=min(bw[4]), **metrics(eq))
