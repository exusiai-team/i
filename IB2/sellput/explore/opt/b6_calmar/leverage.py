"""Pure-leverage references: B4 x k with B4 caps, and with caps=None. 12 conditions. Writes leverage.csv"""
import sys, itertools
from pathlib import Path
import polars as pl
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b5_sizing"))
import lib as L
env = L.Env(); S = env.S
KS = (0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5)
names = list(S.TIERS["B4"])
rows = []
for basis, slip, cap in itertools.product(L.BASES, (0.5, 1.0), (25_000, 100_000, 1_000_000)):
    for k in KS:
        mult = {n: k for n in names}
        for mode in ("caps", "nocaps"):
            trs = env.trades(basis, slip, mult)
            eq, done, cut = L.portfolio_tail_hook(trs, env.cal, L.gl.RISK_FRAC, cap, env.spot, env.sym, S.TAIL_SCEN,
                                                  env.caps if mode == "caps" else None, hook=L.Legacy())
            m = env.metrics(eq.with_columns(pl.col("equity") / cap))
            rows.append(dict(mode=mode, k=k, basis=basis, slip=slip, capital=cap, cagr=m["cagr"], dd=m["dd"], REP=m["REP"], cuts=cut))
    print(basis, slip, cap, flush=True)
pl.DataFrame(rows).write_csv(HERE / "leverage.csv")
