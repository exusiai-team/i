"""U 口径下 G 系（周一→周二 × m）的稳健性：m 网格（B4X 族）与邻域（robust.draws 40 次，同一组随机数，$25k、slip 0.5）。
输出 out/unified_mgrid.csv、out/unified_nb.csv。"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import polars as pl

import common as C
import r3_gapaware as R3
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

NB = {"B4": ("B4", 1.0), "B4G": ("B4", 0.25), "B4X": ("B4X", 1.0), "B4XG": ("B4X", 0.25),
      "C80": ("C80", 1.0), "C80G": ("C80", 0.25), "A5": ("A5", 1.0)}


def w_of(T, m):
    S = TR._lib().S
    return {n: rf * (m if n in R3.MON_TUE else 1.0) for n, rf in S.TIERS[T].items()}


def grid(a):
    T, m, (slip, cap) = a
    S = TR._lib().S
    eq, _, _ = U.run(w_of(T, m), S.tail_scen(T), S.TAIL_CAP.get(T), slip, cap)
    return dict(parent=T, m=m, slip=slip, capital=cap, **TR._lib().metrics(eq))


def nb(a):
    import robust
    lab, i = a
    T, m = NB[lab]
    S = TR._lib().S
    w, k = robust.draws(w_of(T, m), robust.N)[i]
    caps = S.TAIL_CAP.get(T)
    if caps is not None:
        caps = {wd: tuple(c * k for c in v) for wd, v in caps.items()}
    eq, _, _ = U.run(w, S.tail_scen(T), caps, 0.5, 25_000)
    return dict(tier=lab, draw=i, **TR._lib().metrics(eq))


def main():
    with Pool(14) as p:
        g = p.map(grid, [(T, m, c) for T in ("B4X",) for m in (0.0, 0.1, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75) for c in U.CONDS])
        pl.DataFrame(g).write_csv(C.OUT / "unified_mgrid.csv")
        n = p.map(nb, [(lab, i) for lab in NB for i in range(40)], chunksize=4)
        pl.DataFrame(n).write_csv(C.OUT / "unified_nb.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(250)
    print(pl.DataFrame(g).group_by("m").agg(pl.col("cagr").median().round(3), pl.col("dd").median().round(4),
                                             pl.col("calmar").median().round(2)).sort("m"))
    d = pl.DataFrame(n).filter(pl.col("draw") > 0)
    print(d.group_by("tier").agg(pl.col("cagr").median().round(3), pl.col("dd").median().round(4),
                                 pl.col("dd").quantile(0.1).round(4).alias("dd_p10"), pl.col("calmar").median().round(2),
                                 pl.col("calmar").quantile(0.1).round(2).alias("cal_p10")).sort("tier"))


if __name__ == "__main__":
    main()
