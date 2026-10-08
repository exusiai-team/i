"""冒烟：u2_patch 能导入、缓存能读、old / U 各复现 C 8% + W1 15%（整数张）。"""
import u2_patch as P
from s10_frontier import *
for u in (False, True):
    P.use(u)
    r = run_multi([leg_core(0.10, 0.08), leg_fri_g(0.10, 0.15)], 0.7, frac=False)
    print("U" if u else "old", {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items() if k in ("cagr_FULL", "dd_FULL", "sh_FULL", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP")})
