"""R3 第三步：周一→周二降到 m 倍（B4G = B4 的 iwm_mon1 / iwm_mon1_w4 × 0.25，C80G 同理）的稳健性。

1. m 细网格（0 … 1），README 12 + 补缺口 8 + gap25 4 个条件，持有到期（回测原样）与到期处理口径（expiry_rule MIN_0.25%）各一遍。
2. 邻域（r1_robust/robust.draws，40 次，同一组随机数）：README $25k、gap25 $25k、补缺口 $100k，slip 0.5。
3. 账本尾部：README 12 个条件下周五组 / 周一组账本在 A5 细网格情景的历史最坏值（与 feedback.book_tail 同口径）。
输出 out/r3_b4g_{grid,nb,tail}.csv。
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import gapfill as GF
import r3_gapaware as R3
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

MS = (0.0, 0.1, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0)
PARENTS = ("B4", "C80", "A5")
EXP = "min_0.0025"


def weights(T: str, m: float) -> dict:
    S = TR._lib().S
    return {n: rf * (m if n in R3.MON_TUE else 1.0) for n, rf in S.TIERS[T].items()}


def _spot():
    if R3._SPOT is None:
        lib = TR._lib()
        R3._SPOT = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    return R3._SPOT


def run(T, w, kind, cond, model="hold", capscale=1.0):
    basis, slip, cap = cond
    lib = TR._lib()
    S = lib.S
    tr, sym = R3.build(w, slip, lib.Gates(basis=basis), kind != "readme")
    if model != "hold":
        tr = ER.adjust(tr, sym, slip, model)
    caps = S.TAIL_CAP.get(T)
    if caps is not None and capscale != 1.0:
        caps = {wd: tuple(c * capscale for c in v) for wd, v in caps.items()}
    eq, done = R3.portfolio(tr, lib.CAL, cap, _spot(), sym, S.tail_scen(T), caps, {"RUTW": 0.1} if kind == "gap25" else {})
    return eq.with_columns(pl.col("equity") / cap), done, sym


def grid_job(args):
    T, m, kind, cond, model = args
    eq, done, _ = run(T, weights(T, m), kind, cond, model)
    return dict(parent=T, m=m, kind=kind, basis=cond[0], slip=cond[1], capital=cond[2], model=model, n=len(done),
                **TR._lib().metrics(eq))


def nb_job(args):
    import robust
    T, m, kind, cond, i = args
    w, k = robust.draws(weights(T, m), robust.N)[i]
    eq, _, _ = run(T, w, kind, cond, "hold", k)
    return dict(parent=T, m=m, kind=kind, capital=cond[2], draw=i, **TR._lib().metrics(eq))


def tail_job(args):
    import tail
    T, m, cond = args
    lib = TR._lib()
    eq, done, sym = run(T, weights(T, m), "readme", cond)
    cap = cond[2]
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(lib.CAL, np.concatenate([[cap], v[:-1]])))
    scen = lib.S.tail_scen("A5")
    return [dict(parent=T, m=m, basis=cond[0], slip=cond[1], capital=cap, wd=wd, d_iwm=scen[j][0], d_spy=scen[j][1], v=x)
            for wd in (0, 4) for j, x in enumerate(tail.book_worst(done, lib.CAL, lib.SPOT, sym, scen, prev, weekdays={wd}))]


def main():
    conds = [("readme", c) for c in R3.README12] + [("gapfill", c) for c in GF.CONDS] + [("gap25", c) for c in R3.GAP25]
    gjobs = [(T, m, k, c, mod) for T in PARENTS for m in MS for k, c in conds for mod in ("hold", EXP)]
    ncond = [("readme", ("readme", 0.5, 25_000)), ("gap25", ("readme", 0.5, 25_000)), ("gapfill", ("readme", 0.5, 100_000))]
    njobs = [(T, m, k, c, i) for T in PARENTS for m in (0.25, 1.0) for k, c in ncond for i in range(40)]
    tjobs = [(T, m, c) for T in PARENTS for m in (0.25, 1.0) for c in R3.README12]
    with Pool(14) as pool:
        g = pool.map(grid_job, gjobs, chunksize=4)
        pl.DataFrame(g).write_csv(C.OUT / "r3_b4g_grid.csv")
        nb = pool.map(nb_job, njobs, chunksize=4)
        pl.DataFrame(nb).write_csv(C.OUT / "r3_b4g_nb.csv")
        tl = [r for x in pool.map(tail_job, tjobs) for r in x]
        pl.DataFrame(tl).write_csv(C.OUT / "r3_b4g_tail.csv")
    print(len(g), len(nb), len(tl))


if __name__ == "__main__":
    main()
