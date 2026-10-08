"""基线复现 + Legacy 钩子与 tail.portfolio_tail 逐位一致（3 资金 x 2 slip x 2 口径）。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib
import tail
from lib import gl

env = lib.Env()
diffs = []
for basis in lib.BASES:
    for slip in gl.SLIPS:
        tr = env.trades(basis, slip)
        for cap in gl.CAPITALS:
            a, _, ca = tail.portfolio_tail(tr, env.cal, 0.1, cap, env.spot, env.sym, env.S.TAIL_SCEN, env.caps)
            b, _, cb = lib.portfolio_tail_hook(tr, env.cal, 0.1, cap, env.spot, env.sym, env.S.TAIL_SCEN, env.caps)
            diffs.append(float((a["equity"] - b["equity"]).abs().max()))
            assert ca == cb
assert max(diffs) == 0.0, diffs
print("EQUIV OK runs", len(diffs), "max abs diff", max(diffs))
for cap in gl.CAPITALS:
    eq, _, cut = env.run("readme", 0.5, cap)
    m = env.metrics(eq)
    print("readme/0.5", cap, round(m["cagr"] * 100, 1), round(m["dd"] * 100, 2), "REP", round(m["REP"] * 100), "cuts", cut)
