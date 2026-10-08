"""F02：定稿候选的压力与稳健性——月度表、崩盘窗口、滑点、佣金、单笔上限、到期集中度。"""
import numpy as np, polars as pl
from final import SPX30, SPX45, VIX60, run, summary, monthly
MIXES = {"SPX30+VIX60": {"spx30": {"cfg": SPX30, "w": 0.7}, "vix60": {"cfg": VIX60, "w": 0.3}},
         "SPX30+45+VIX60": {"spx30": {"cfg": SPX30, "w": 0.45}, "spx45": {"cfg": SPX45, "w": 0.25}, "vix60": {"cfg": VIX60, "w": 0.3}}}
rows = []
for mix, st in MIXES.items():
    for slip in (0.5, 1.0):
        for rf in (0.01, 0.02):
            eq, done = run(st, rf, max_util=0.6, slip=slip)
            s = summary(eq); rows.append({"mix": mix, "slip": slip, "rf": rf, **s})
            print(f"{mix:16s} slip={slip} rf={rf:.3f} ALL cagr {s['all_cagr']:.1%} dd {s['all_maxdd']:.1%} sharpe {s['all_sharpe']:.2f} | IS {s['is_cagr']:.1%}/{s['is_maxdd']:.1%} OOS {s['oos_cagr']:.1%}/{s['oos_maxdd']:.1%}", flush=True)
            if mix == "SPX30+VIX60" and slip == 0.5 and rf == 0.02:
                eq.write_parquet("out/f02_eq.parquet")
pl.DataFrame(rows).write_parquet("out/f02.parquet")
eq = pl.read_parquet("out/f02_eq.parquet")
with pl.Config(tbl_width_chars=250, float_precision=3):
    print("\n月度收益 (SPX30+VIX60, slip=0.5, rf=0.02):"); print(monthly(eq))
v = eq["equity"].to_numpy(); dd = v / np.maximum.accumulate(v) - 1
i = int(dd.argmin())
j = int(np.argmax(v[:i+1]))
print("最深回撤:", eq["date"][i], f"{dd[i]:.1%}", " 峰值日:", eq["date"][j])
seg = eq.slice(j + 1, i - j)
print("回撤归因（峰值→谷底，各流日收益之和）:", {c: round(float(seg[c].sum()), 4) for c in eq.columns if c.startswith("r_")})
for a, z in [((2024,7,15),(2024,8,20)), ((2025,2,18),(2025,4,30)), ((2026,2,20),(2026,4,10))]:
    s2 = eq.filter(pl.col("date").is_between(pl.date(*a), pl.date(*z)))
    vv = s2["equity"].to_numpy(); d2 = (vv / np.maximum.accumulate(vv) - 1).min()
    print(f"窗口 {a}→{z}: 窗口内最大回撤 {d2:.1%}; 各流累计", {c: round(float(s2[c].sum()), 4) for c in eq.columns if c.startswith("r_")})
w = eq.filter(pl.col("date").is_between(pl.date(2025,3,20), pl.date(2025,5,15)))
print("\n2025-04 崩盘窗口逐日:"); 
with pl.Config(tbl_rows=45, float_precision=4):
    print(w.with_columns((pl.col("equity") / w["equity"][0] - 1).alias("cum")).select("date", "util", "cum", pl.col("^r_.*$")))
