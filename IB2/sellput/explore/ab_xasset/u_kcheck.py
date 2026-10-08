"""U 口径下默认档（C80G / B4G / B4XG）的倍数在 G 系语境里重看。

问题：u_chain.py --cur 按原选法在 U 上重放倍数，B3 的 k = 1.14、B4X 的 × 1.1、C80 的 × 0.8 都不再过各自原来的规则；
但这些规则作用在还带着 2024-02-13 的非 G 父档上，而默认档是 G 系（周一→周二 × 0.25）。这里直接在 G 语境里扫倍数。
  B4G   (B2 × k + iwm_fri2 0.10，周一→周二 × 0.25)，B4 的尾部情景与上限；k ∈ 1.00–1.30（现行 1.14）。
  B4XG  B4G 的权重 × x，B4X 的 16 情景 / 95% 上限；x ∈ 1.00–1.40（现行 1.1）。
  C80G  C × k，周一→周二 × 0.25，不设预算；k ∈ 0.60–1.20（现行 0.80）。
选法（事先定）：6 个条件中位 Calmar；平台 = ≥ 95% 最高值；现行值在平台内就保留，否则换成平台中点。
输出 out/u_kcheck.csv。
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

MON_TUE = ("iwm_mon1", "iwm_mon1_w4")
CUR = {"B4G": 1.14, "B4XG": 1.1, "C80G": 0.8}


def spec(fam, k):
    S = TR._lib().S
    g = lambda w: {n: v * (0.25 if n in MON_TUE else 1.0) for n, v in w.items()}  # noqa: E731
    if fam == "B4G":
        return g({**{n: v * k for n, v in S.TIERS["B2"].items()}, "iwm_fri2": 0.10}), S.TAIL_SCEN, S.TAIL_CAP["B4"]
    if fam == "B4XG":
        return {n: v * k for n, v in S.TIERS["B4G"].items()}, S.tail_scen("B4X"), S.TAIL_CAP["B4X"]
    return g({n: v * k for n, v in S.TIERS["C"].items()}), (), None


def job(a):
    fam, k, (slip, cap) = a
    w, sc, cp = spec(fam, k)
    eq, _, _ = U.run(w, sc, cp, slip, cap)
    return dict(fam=fam, k=k, slip=slip, capital=cap, **{x: float(y) for x, y in TR._lib().metrics(eq).items()})


GRID = {"B4G": [round(1.0 + 0.02 * i, 2) for i in range(16)], "B4XG": [1.0, 1.05, 1.1, 1.15, 1.2, 1.25, 1.3, 1.4],
        "C80G": [round(0.6 + 0.05 * i, 2) for i in range(13)]}


def main():
    with Pool(8) as p:
        df = pl.DataFrame(p.map(job, [(f, k, c) for f, ks in GRID.items() for k in ks for c in U.CONDS]))
    df.write_csv(C.OUT / "u_kcheck.csv")
    s = df.group_by("fam", "k").agg(pl.col("calmar").median().alias("cal"), pl.col("cagr").median(), pl.col("dd").median(),
                                     pl.col("REP").median()).sort("fam", "k")
    pl.Config.set_tbl_rows(100)
    print(s.with_columns(pl.col(pl.Float64).round(3)))
    for f in GRID:
        g = s.filter(pl.col("fam") == f)
        top = g["cal"].max()
        plat = g.filter(pl.col("cal") >= 0.95 * top)["k"].to_list()
        print(f, "best", g.sort("cal", descending=True)["k"][0], "plateau", plat, "current", CUR[f], "in plateau", CUR[f] in plat)


if __name__ == "__main__":
    main()
