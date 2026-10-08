"""R1-1：B4 稳健性体检（只诊断，不改档位）。全部用真实 EOD 面板 + 正式 tail.portfolio_tail。

A 结构邻居：逐条流把 Δ / 宽度 / 到期挪到相邻格点，以及全部 IWM 流 Δ 同时挪动（尾部上限不变）。
B 权重扰动：每条流权重独立乘 exp(σ·N(0,1))，σ = 0.1 / 0.2 / 0.3，各 200 次（种子固定）。
C 门槛：VIX 上限、周五 VIX/VIX3M 上限、FOMC 规则开关。
D 尾部上限整体 × 0.8–1.2。
E 留一条流：删掉某条流（其余不动）。
条件：$25k / $1M × slip 0.5 / 1.0，README 日历。输出 out/audit_<section>.csv。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B audit.py [A B C D E]
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

COND = [(25_000, 0.5), (25_000, 1.0), (1_000_000, 0.5), (1_000_000, 1.0)]
GRID_D = {"IWM": [0.15, 0.20, 0.25, 0.30, 0.40], "SPY": [0.15, 0.20, 0.30, 0.40]}
GRID_W = [0.01, 0.02, 0.04, 0.08]
GRID_H = [1, 2, 3, 4, 5, 6, 8, 10]


def _nb(v, grid):
    i = grid.index(v)
    return [grid[j] for j in (i - 1, i + 1) if 0 <= j < len(grid)]


def evaluate(job):
    from lib import Gates, S, metrics, run
    label, defs, w, gates, capscale = job
    caps = {wd: tuple(c * capscale for c in v) for wd, v in S.TAIL_CAP["B4"].items()}
    out = []
    for cap, slip in COND:
        eq, done, cut = run(defs, w, slip, cap, gates or Gates(), S.tail_scen("B4"), caps)
        out.append(dict(label=label, capital=cap, slip=slip, cuts=cut, n=len(done), **metrics(eq)))
    return out


def jobs_A():
    from lib import tier_defs
    defs, w = tier_defs("B4")
    J = []
    for n, d in defs.items():
        for k, grid in (("delta", GRID_D[d["sym"]]), ("width", GRID_W)):
            for v in _nb(d[k], grid):
                J.append((f"{n}.{k}={v}", {**defs, n: {**d, k: v}}, w, None, 1.0))
        if d["H"] >= 2:
            for v in _nb(d["H"], GRID_H):
                if d["wd"] in (0, 4) and d["sym"] == "IWM" and v > 3:
                    continue
                J.append((f"{n}.H={v}", {**defs, n: {**d, "H": v}}, w, None, 1.0))
        if d["tp"] is not None:
            for v in (0.2, 0.4, None):
                J.append((f"{n}.tp={v}", {**defs, n: {**d, "tp": v}}, w, None, 1.0))
    for v in (0.15, 0.25):
        J.append((f"all_iwm.delta={v}", {n: ({**d, "delta": v} if d["sym"] == "IWM" else d) for n, d in defs.items()},
                  w, None, 1.0))
    return J


def jobs_B():
    from lib import tier_defs
    defs, w = tier_defs("B4")
    J = []
    for sigma in (0.1, 0.2, 0.3):
        rng = np.random.default_rng(int(sigma * 100))
        for i in range(200):
            f = np.exp(sigma * rng.standard_normal(len(w)))
            J.append((f"w_sigma{sigma}_{i}", defs, {n: x * fi for (n, x), fi in zip(w.items(), f)}, None, 1.0))
    return J


def jobs_C():
    from lib import Gates, tier_defs
    defs, w = tier_defs("B4")
    J = [(f"vix_max={v}", defs, w, Gates(vix_max=v), 1.0) for v in (20.0, 22.5, 25.0, 27.5, 32.5, 35.0, 99.0)]
    J += [(f"ts_max={v}", defs, w, Gates(ts_max=v), 1.0) for v in (0.85, 0.9, 0.95, 1.05, 1.1, None)]
    J += [("fomc=off", defs, w, Gates(fomc=False), 1.0)]
    return J


def jobs_D():
    from lib import tier_defs
    defs, w = tier_defs("B4")
    return [(f"capscale={k}", defs, w, None, k) for k in (0.8, 0.9, 0.95, 1.05, 1.1, 1.2)]


def jobs_E():
    from lib import tier_defs
    defs, w = tier_defs("B4")
    return [(f"drop={n}", defs, {m: x for m, x in w.items() if m != n}, None, 1.0) for n in w]


def main():
    secs = sys.argv[1:] or list("ABCDE")
    from lib import OUT, tier_defs
    OUT.mkdir(exist_ok=True)
    defs, w = tier_defs("B4")
    base = evaluate(("B4", defs, w, None, 1.0))
    with Pool(8) as pool:
        for s in secs:
            J = globals()[f"jobs_{s}"]()
            rows = [r for rs in pool.imap(evaluate, J, chunksize=4) for r in rs] + base
            df = pl.DataFrame(rows)
            b = pl.DataFrame(base).select("capital", "slip", pl.col("cagr").alias("b_cagr"), pl.col("dd").alias("b_dd"),
                                         pl.col("calmar").alias("b_calmar"))
            df = df.join(b, on=["capital", "slip"]).with_columns(
                ((pl.col("cagr") - pl.col("b_cagr")) * 100).alias("dcagr_pp"),
                ((pl.col("dd") - pl.col("b_dd")) * 100).alias("ddd_pp"),
                (pl.col("calmar") / pl.col("b_calmar") - 1).alias("dcalmar"))
            df.write_csv(OUT / f"audit_{s}.csv")
            print(f"== {s}: {len(J)} 个候选")
            summ = (df.group_by("label", maintain_order=True)
                    .agg(pl.col("dcagr_pp").median().round(1).alias("med_dcagr"), pl.col("ddd_pp").median().round(2).alias("med_ddd"),
                         (pl.col("dcalmar").median() * 100).round(1).alias("med_dcalmar%"),
                         (pl.col("dcalmar").min() * 100).round(1).alias("min_dcalmar%"),
                         ((pl.col("cagr") > pl.col("b_cagr")) & (pl.col("dd") > pl.col("b_dd"))).sum().alias("dual"),
                         pl.col("cagr").filter((pl.col("capital") == 25_000) & (pl.col("slip") == 0.5)).first().round(3).alias("cagr25"),
                         pl.col("dd").filter((pl.col("capital") == 25_000) & (pl.col("slip") == 0.5)).first().round(4).alias("dd25")))
            with pl.Config(tbl_rows=80, tbl_width_chars=200):
                if s == "B":
                    sm = summ.with_columns(pl.col("label").str.extract(r"(w_sigma[\d.]+)").alias("g"))
                    print(sm.group_by("g").agg(
                        pl.col("med_dcalmar%").quantile(0.05).alias("p5_dcalmar%"), pl.col("med_dcalmar%").median().alias("p50_dcalmar%"),
                        pl.col("med_dcalmar%").quantile(0.95).alias("p95_dcalmar%"), (pl.col("med_dcalmar%") > 0).mean().alias("frac_better"),
                        pl.col("med_dcagr").quantile(0.05).alias("p5_dcagr"), pl.col("med_ddd").quantile(0.05).alias("p5_ddd")).sort("g"))
                else:
                    print(summ)


if __name__ == "__main__":
    main()
