"""R2 phase 1: neighbourhood-robust coordinate search for B4R weights. Uses IS fields only (no REP/full-sample)."""
from __future__ import annotations

import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r1_robust"))
OUT = Path(__file__).resolve().parent / "out"
COND = [(25_000, 0.5), (1_000_000, 0.5)]
NDRAW = 41                      # draws() element 0 is the origin -> 40 neighbours
MULTS = (0.75, 0.9, 1.1, 1.3)
GLOBAL = (0.9, 1.1)
MAXSWEEP, MINGAIN = 4, 0.01


def J(weights):
    """Median (over 40 neighbours) of IS Calmar, averaged over the two conditions. IS fields only."""
    import numpy as np
    from lib import tier_defs
    from robust import draws, eval_point
    defs, _ = tier_defs("B4")
    dr = draws(weights, NDRAW)[1:]
    out = []
    for cap, slip in COND:
        v = []
        for w, k in dr:
            m = eval_point(defs, w, slip, cap, capscale=k)
            v.append(m["IS"] / -m["IS_dd"])
        out.append(float(np.median(v)))
    return float(np.mean(out)), out


def _j(item):
    label, w = item
    return label, w, J(w)


def moves(w):
    ms = []
    for n in w:
        for m in MULTS:
            ms.append((f"{n}x{m}", {**w, n: w[n] * m}))
        if w[n] < 0.05:
            ms.append((f"{n}->0", {k: v for k, v in w.items() if k != n}))
    for g in GLOBAL:
        ms.append((f"global x{g}", {k: v * g for k, v in w.items()}))
    return ms


def main():
    from lib import tier_defs
    _, w0 = tier_defs("B4")
    log = open(OUT / "search_log.txt", "w", encoding="utf-8")

    def P(*a):
        s = " ".join(str(x) for x in a)
        print(s, flush=True)
        log.write(s + "\n")
        log.flush()

    t = time.time()
    w = dict(w0)
    j, js = J(w)
    P(f"cost of one J (80 backtests incl. cache warm): {time.time() - t:.1f}s")
    P(f"start J={j:.4f} per-cond={js}")
    path = [dict(sweep=0, move="start", J=j, J25=js[0], J1M=js[1], weights=dict(w))]
    with Pool(6) as pool:
        for sw in range(1, MAXSWEEP + 1):
            t = time.time()
            res = pool.map(_j, moves(w))
            res.sort(key=lambda r: -r[2][0])
            for lab, _, (jj, _) in res[:5]:
                P(f"  sweep {sw} top: {lab:24s} J={jj:.4f} ({jj / j - 1:+.2%})")
            lab, wn, (jj, jjs) = res[0]
            P(f"sweep {sw}: {len(res)} moves in {time.time() - t:.0f}s; best {lab} J={jj:.4f} gain {jj / j - 1:+.2%}")
            if jj / j - 1 <= MINGAIN:
                P("stop: best gain <= 1%")
                break
            w, j = wn, jj
            path.append(dict(sweep=sw, move=lab, J=jj, J25=jjs[0], J1M=jjs[1], weights=dict(w)))
            P("  accepted ->", {k: round(v, 5) for k, v in w.items()})
    (OUT / "b4r_weights.json").write_text(json.dumps(dict(B4R=w, B4=w0, path=path), indent=1))
    P("final B4R:", {k: round(v, 5) for k, v in w.items()})


if __name__ == "__main__":
    main()
