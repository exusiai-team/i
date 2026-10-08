"""u2_i1_acct 里 6/6（或 5/6）双优的变体的第二、三阶段验收：账本尾部（周末 / 周一，同跌 3% / 4.7%，6 个条件取最坏）与邻域。

问题：6 个条件年化更高且回撤不深只是第一关；README / u_select 的晋级还要求账本尾部不比同档基线深，邻域（robust.draws 40 次，
$25k slip 0.5）Calmar 中位更高。三条都过才算替代。
方法：同 u_select.main_report 的判定，只是变体用 u2_i1_acct.VARS；逐条件的账本尾部用 u2_i1_lib.book_worst2。
输出 out/u2_i1_stage2.csv（逐条件 + 账本）、out/u2_i1_stage2_nb.csv（邻域）、out/u2_i1_stage2_sum.csv（判定）。
用法：python -B u2_i1_stage2.py run ；python -B u2_i1_stage2.py sum
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import u2_i1_acct as A
import u2_i1_lib as L

sys.path.insert(0, str(C.OPT / "r1_robust"))

PAIRS = [("A5", "G:rich_mon<0.01"), ("A5", "S:swap_fri_w2"), ("A5", "C:cpi_all"), ("A5", "C:cpi_ex0213"), ("A5", "C:cpi_only0213"),
         ("B4", "G:rich_mon<0.01"), ("B4", "S:swap_fri_w2"), ("B4", "G:rich_fri<0.015"), ("B4", "C:cpi_all"), ("B4", "C:cpi_ex0213"),
         ("B4XG", "G:rich_mon<0.01"), ("C", "S:swap_fri_w2"), ("C", "C:cpi_all"), ("C", "C:cpi_ex0213"),
         ("B4G", "G:rich_mon<0.01"), ("B4G", "S:swap_fri_w2"), ("C80G", "S:swap_fri_w2"), ("B4G", "C:cpi_all"), ("C80G", "C:cpi_all"),
         ("B4XG", "C:cpi_all")]


def spec(tier, vn):
    v = A.VARS[vn]
    w, sc, cp = L.tier_spec(tier)
    if "wt" in v:
        w, sc, cp = v["wt"]()(tier, w, sc, cp)
    return w, sc, cp, (v["var"]() if "var" in v else L.Var()), (v["tf"]() if "tf" in v else None)


def cond_job(a):
    tier, vn, cond = a
    w, sc, cp, var, tf = spec(tier, vn)
    r = L.cond_row(f"{tier}|{vn}", w, sc, cp, cond, var, ledger=True, tfilter=tf)
    return dict(tier=tier, variant=vn, **r)


def nb_job(a):
    import robust
    tier, vn, i = a
    w, sc, cp, var, tf = spec(tier, vn)
    wi, k = robust.draws(w, robust.N)[i]
    eq, _, _ = L.run(wi, sc, robust.scale_caps(cp, k), 0.5, 25_000, var, tfilter=tf)
    return dict(tier=tier, variant=vn, draw=i, **L.metrics(eq))


def main_run():
    vs = sorted({(t, "base") for t, _ in PAIRS} | set(PAIRS))
    with Pool(3) as p:
        cond = pl.DataFrame(p.map(cond_job, [(t, v, c) for t, v in vs for c in L.CONDS], chunksize=3))
        nb = pl.DataFrame(p.map(nb_job, [(t, v, i) for t, v in vs for i in range(1, 40)], chunksize=6))
    cond.write_csv(C.OUT / "u2_i1_stage2.csv")
    nb.write_csv(C.OUT / "u2_i1_stage2_nb.csv")


def main_sum():
    cond = pl.read_csv(C.OUT / "u2_i1_stage2.csv")
    nb = pl.read_csv(C.OUT / "u2_i1_stage2_nb.csv")
    nbs = nb.group_by("tier", "variant").agg(nb_cal=pl.col("calmar").median(), nb_cagr=pl.col("cagr").median(), nb_dd=pl.col("dd").median())
    rows = []
    for t, v in PAIRS:
        a = cond.filter((pl.col("tier") == t) & (pl.col("variant") == v))
        b = cond.filter((pl.col("tier") == t) & (pl.col("variant") == "base"))
        j = a.join(b, on=["slip", "capital"], suffix="_b")
        dual = int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
        tails = {c: (float(a[c].min()), float(b[c].min())) for c in ("mon3", "mon47", "wkd3", "wkd47")}
        tail_ok = all(x >= y - 1e-9 for x, y in tails.values())
        na = nbs.filter((pl.col("tier") == t) & (pl.col("variant") == v)).row(0, named=True)
        nbb = nbs.filter((pl.col("tier") == t) & (pl.col("variant") == "base")).row(0, named=True)
        m = a.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        mb = b.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        rows.append(dict(tier=t, variant=v, cagr=m["cagr"], dd=m["dd"], cagr_b=mb["cagr"], dd_b=mb["dd"], dual=dual, tail_ok=tail_ok,
                         **{f"{c}": x for c, (x, _) in tails.items()}, **{f"{c}_b": y for c, (_, y) in tails.items()},
                         nb_cal=na["nb_cal"], nb_cal_b=nbb["nb_cal"], promote=dual == 6 and tail_ok and na["nb_cal"] > nbb["nb_cal"]))
    out = pl.DataFrame(rows)
    out.write_csv(C.OUT / "u2_i1_stage2_sum.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(300); pl.Config.set_tbl_cols(-1)
    print(out.with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    main_run() if sys.argv[1] == "run" else main_sum()
