"""Step 1：A4 自己的细网格最坏账本（12 条件、周一/周五）→ caps_A4_fine.json；A 的上限直接复用 r2_cstruct 并核对 TAIL_CAP['A5']；
确认 A4 在自己的上限下从不被削（与无上限逐位一致）。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def worst(args):
    import tail
    from lib import CAL, SPOT, S, Gates, run, stream_def
    base, (basis, slip, cap) = args
    w = base_w(base)
    d = {n: stream_def(n) for n in w}
    eq, done, _ = run(d, w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, None)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    fs = fine_scen()
    return {wd: tail.book_worst(done, CAL, SPOT, sym_of(d), fs, prev, weekdays={wd}) for wd in WDS}


def check(args):
    from lib import S, Gates, metrics, run, stream_def
    base, caps, (basis, slip, cap) = args
    w = base_w(base)
    d = {n: stream_def(n) for n in w}
    e0, _, _ = run(d, w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, None)
    e1, _, cut = run(d, w, slip, cap, Gates(basis=basis), fine_scen(), caps)
    return cut, bool(np.array_equal(e0["equity"].to_numpy(), e1["equity"].to_numpy()))


def main():
    from lib import S
    fs = fine_scen()
    with Pool(8) as pool:
        ws = pool.map(worst, [("A4", c) for c in COND12])
        caps = {wd: tuple(float(np.floor(-min(x[wd][j] for x in ws) * 1e4) / 1e4 + 1e-4) for j in range(len(fs))) for wd in WDS}
        (OUT / "caps_A4_fine.json").write_text(json.dumps({str(k): v for k, v in caps.items()}))
        r = pool.map(check, [("A4", caps, c) for c in COND12])
    print("A4 cuts per cond:", [x[0] for x in r], "identical to uncapped:", all(x[1] for x in r))
    capsA = json.loads((HERE.parent / "r2_cstruct" / "out" / "caps_A_fine.json").read_text())
    (OUT / "caps_A_fine.json").write_text(json.dumps(capsA))
    A = load_caps("A")
    print("A caps == TAIL_CAP['A5']:", all(tuple(A[wd]) == tuple(S.TAIL_CAP["A5"][wd]) for wd in WDS))
    for wd in WDS:
        print(wd, "A4 cap < A cap in", sum(a < b for a, b in zip(caps[wd], A[wd])), "of 34; A4/A cap ratio at 12%:", round(caps[wd][fs.index((0.12, 0.12))] / A[wd][fs.index((0.12, 0.12))], 3),
              "at 4.7%:", round(caps[wd][fs.index((0.047, 0.047))] / A[wd][fs.index((0.047, 0.047))], 3))


if __name__ == "__main__":
    main()
