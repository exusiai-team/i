"""F07：SPXW 周五→周一 put 价差，账户级（每笔最大亏损 = rf × 权益，sellput/README.md 同口径），对照 README 计划 C 71.2%/−12.4%。"""
from datetime import date
import polars as pl
from bt import stats
from final import run, summary
SEG = [("P0", None, date(2023, 12, 31)), ("DEV", date(2024, 1, 1), date(2025, 6, 30)), ("REP", date(2025, 7, 1), None)]
def wk(delta, width):
    return {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 3, "lo": 3, "hi": 3, "put": (delta, width)}, "rule": {}}
rows = []
for delta, width in ((0.40, 0.04), (0.30, 0.04), (0.20, 0.02), (0.40, 0.08), (0.30, 0.02)):
    for entry in ("fri", "fri_vix30"):
        for rf in (0.3, 0.5, 0.7):
            eq, done = run({"wk": {"cfg": wk(delta, width), "w": 1.0, "entry": entry, "scale": 1.0}}, rf, max_util=1.0, interest=True)
            s = summary(eq)
            seg = {n: stats(eq, a, z)["cagr"] for n, a, z in SEG}
            n = len(done)
            rows.append({"delta": delta, "width": width, "entry": entry, "rf": rf, "n": n, **s, **{f"cagr_{k}": v for k, v in seg.items()}})
            print(f"{delta:.2f}Δ/{width:.0%} {entry:9s} rf={rf} n={n} | CAGR {s['all_cagr']:.1%} DD {s['all_maxdd']:.1%} Sharpe {s['all_sharpe']:.2f} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%} | 最差月 {s['all_worst_m']:.1%}", flush=True)
pl.DataFrame(rows).write_parquet("out/f07.parquet")
