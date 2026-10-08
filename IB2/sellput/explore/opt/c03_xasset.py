"""C03：跨资产流与 SPX 核心流的相关性（全样本 + 压力窗口）及组合。用法：python c03_xasset.py 'TLT|call|21|0.15|0.08|hold' ..."""
import sys, numpy as np, polars as pl
import combo
from combo import stream, report
from data import ENRICHED
combo._CALS["s01b"] = combo._cal("s01")
names = sys.argv[1:]
cal = set(combo._cal("s01"))
for n in names:
    sym = n.split("|")[0]
    combo._CALS[f"s08_{sym}"] = sorted(pl.read_parquet(ENRICHED / f"{sym}_dte50.parquet", columns=["date"])["date"].unique().to_list())
    cal |= set(combo._CALS[f"s08_{sym}"])
cal = sorted(cal); c = np.array(cal)
core = stream("s01b", "put|30|0.1|0.08|tp50", cal)
W = [("2024-08", (2024,7,24), (2024,8,12)), ("2025-04", (2025,3,26), (2025,4,21)), ("2026-03", (2026,2,25), (2026,3,31)), ("2023-10", (2023,9,15),(2023,10,31))]
from datetime import date
for n in names:
    x = stream(f"s08_{n.split('|')[0]}", n, cal)
    wk = lambda v: np.add.reduceat(v, np.arange(0, len(v), 5))
    line = f"{n:30s} corr day {np.corrcoef(core, x)[0,1]:+.2f} week {np.corrcoef(wk(core), wk(x))[0,1]:+.2f} |"
    for lab, a, z in W:
        m = (c >= date(*a)) & (c <= date(*z))
        line += f" {lab}: core {core[m].sum():+.3f} this {x[m].sum():+.3f};"
    print(line)
    for wt in (0.25, 0.5):
        r = report((1 - wt) * core + wt * x, cal)
        print(f"   w={wt}: IS ratio {r['is_ratio']:.2f} sh {r['is_sharpe']:.2f} | OOS ratio {r['oos_ratio']:.2f} sh {r['oos_sharpe']:.2f} | ALL ratio {r['all_ratio']:.2f} sh {r['all_sharpe']:.2f}")
r = report(core, cal); print(f"core alone: IS ratio {r['is_ratio']:.2f} sh {r['is_sharpe']:.2f} | OOS ratio {r['oos_ratio']:.2f} sh {r['oos_sharpe']:.2f} | ALL ratio {r['all_ratio']:.2f} sh {r['all_sharpe']:.2f}")
