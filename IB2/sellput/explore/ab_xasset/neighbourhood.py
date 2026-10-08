"""R1 口径的邻域：C × 0.80（C80）对 A5，80 次抽样配对（权重 × exp(0.1·N)、尾部上限 × U(0.95, 1.05)，按流名取同一组随机数）。

两个口径各跑一次：readme（IWM 原样，$25k、slip 0.5）与 gapfill（RUTW 补 IWM 周二到期缺口，$1M、slip 0.5）。
C 没有尾部上限，上限扰动只作用于 A5。输出 out/neighbourhood.csv 与配对摘要。
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import feedback as F
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

N = 80
K = 0.80


def weights():
    S = TR._lib().S
    return {"A5": dict(S.TIERS["A5"]), "C80": {n: w * K for n, w in S.TIERS["C"].items()}}


def one(args):
    label, i, w, capscale, fill, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tier = "A5" if label == "A5" else "C"
    caps = S.TAIL_CAP.get(tier)
    if caps is not None:
        caps = {wd: tuple(c * capscale for c in v) for wd, v in caps.items()}
    tr, sym = F.build(w, slip, lib.Gates(basis=basis), fill, 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = GF.portfolio_tail(tr, lib.CAL, 0.1, cap, spot, sym, S.tail_scen(tier), caps)
    m = lib.metrics(eq.with_columns(pl.col("equity") / cap))
    return dict(label=label, draw=i, basis_kind="gapfill" if fill else "readme", capital=cap, **m)


def main():
    import robust
    jobs = []
    for label, w in weights().items():
        for fill, cond in ((False, ("readme", 0.5, 25_000)), (True, ("readme", 0.5, 1_000_000))):
            for i, (wi, k) in enumerate(robust.draws(w, N)):
                jobs.append((label, i, wi, k, fill, cond))
    with Pool(6) as pool:
        rows = pool.map(one, jobs)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "neighbourhood.csv")
    for bk in ("readme", "gapfill"):
        a = df.filter((pl.col("label") == "A5") & (pl.col("basis_kind") == bk)).sort("draw")
        c = df.filter((pl.col("label") == "C80") & (pl.col("basis_kind") == bk)).sort("draw")
        a1, c1 = a.filter(pl.col("draw") > 0), c.filter(pl.col("draw") > 0)
        f = lambda x, k: float(np.median(x[k]))  # noqa: E731
        q = lambda x, k: float(np.quantile(x[k], 0.10))  # noqa: E731
        print(f"[{bk}] 点：A5 {a['cagr'][0]:.1%}/{a['dd'][0]:.2%}  C80 {c['cagr'][0]:.1%}/{c['dd'][0]:.2%}")
        print(f"   邻域中位 年化/回撤/Calmar：A5 {f(a1, 'cagr'):.1%}/{f(a1, 'dd'):.2%}/{f(a1, 'calmar'):.2f}  "
              f"C80 {f(c1, 'cagr'):.1%}/{f(c1, 'dd'):.2%}/{f(c1, 'calmar'):.2f}")
        print(f"   10% 分位 回撤/Calmar：A5 {q(a1, 'dd'):.2%}/{q(a1, 'calmar'):.2f}  C80 {q(c1, 'dd'):.2%}/{q(c1, 'calmar'):.2f}")
        print(f"   配对：C80 Calmar 更高 {(c1['calmar'].to_numpy() > a1['calmar'].to_numpy()).mean():.0%}，"
              f"回撤更浅 {(c1['dd'].to_numpy() >= a1['dd'].to_numpy()).mean():.0%}，"
              f"年化更高 {(c1['cagr'].to_numpy() > a1['cagr'].to_numpy()).mean():.0%}")


if __name__ == "__main__":
    main()
