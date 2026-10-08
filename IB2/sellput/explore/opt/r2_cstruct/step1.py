"""Step 1：A 的细网格最坏账本（SCEN_FINE，12 条件，周一/周五）→ out/caps_A_fine.json；并核对 B4L 上限。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def worst(args):
    import tail
    from lib import CAL, SPOT, S, Gates, run
    tier, (basis, slip, cap) = args
    w = weights(tier)
    eq, done, _ = run(defs_of(w), w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, None)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    fs = fine_scen()
    return {wd: tail.book_worst(done, CAL, SPOT, sym, fs, prev, weekdays={wd}) for wd in WDS}


def main():
    from lib import S
    fs = fine_scen()
    assert tuple(S.tail_scen("B4L")) == tuple(fs), "SCEN_FINE != tail_scen(B4L)"
    with Pool(10) as pool:
        ws = pool.map(worst, [("A", c) for c in COND12])
    caps = {wd: tuple(float(np.floor(-min(x[wd][j] for x in ws) * 1e4) / 1e4 + 1e-4) for j in range(len(fs))) for wd in WDS}
    (OUT / "caps_A_fine.json").write_text(json.dumps({str(k): v for k, v in caps.items()}))
    print("n scen", len(fs))
    for wd in WDS:
        print(wd, "A fine caps:", caps[wd])
        print(wd, "B4L caps  :", S.TAIL_CAP["B4L"][wd])
        print(wd, "A cap > B4L cap in", sum(a > b for a, b in zip(caps[wd], S.TAIL_CAP["B4L"][wd])), "of", len(fs), "scenarios")


if __name__ == "__main__":
    main()
