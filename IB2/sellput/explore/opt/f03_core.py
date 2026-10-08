"""F03：核心 SPX 流账户级定稿比较——结构（S01b 平台区）× 入场规则（每天 / 只在下跌日）× 风险预算。"""
import numpy as np, polars as pl
from bt import portfolio
from books import cash_rate
from final import gen_trades, summary
from signals import spx_signals
SIG = {r["date"]: r for r in spx_signals().iter_rows(named=True)}
CORES = {
    "30d/10Δ/8%/tp50": {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}},
    "30d/8Δ/6%/tp50": {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.08, 0.06)}, "rule": {"tp": 0.5}},
    "30d/15Δ/8%/tp50": {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.15, 0.08)}, "rule": {"tp": 0.5}},
    "45d/8Δ/12%/tp50t7": {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 45, "lo": 40, "hi": 50, "put": (0.08, 0.12)}, "rule": {"tp": 0.5, "exit_dte": 7}},
}
cr = cash_rate()
rows = []
for name, cfg in CORES.items():
    base = gen_trades(cfg)
    for entry in ("daily", "down_day"):
        trs = [x for x in base if entry == "daily" or (x.t0 in SIG and (SIG[x.t0]["ret1"] or 0) < 0)]
        for x in trs:
            x.info = {"w": 1.0, "stream": "spx"}
        cal = sorted({d for x in trs for d in x.dates})
        for rf in (0.01, 0.02, 0.03):
            rf_eff = rf * (2 if entry == "down_day" else 1)       # 下跌日约占一半：每笔加倍，平均在场风险相当
            eq, _ = portfolio(trs, cal, rf_eff, max_util=0.6, cash_rate=cr)
            s = summary(eq)
            rows.append({"core": name, "entry": entry, "rf": rf, **s})
            print(f"{name:18s} {entry:8s} rf={rf:.2f} util {s['avg_util']:.2f}/{s['max_util_seen']:.2f} | ALL cagr {s['all_cagr']:.1%} dd {s['all_maxdd']:.1%} sh {s['all_sharpe']:.2f} | IS {s['is_cagr']:.1%}/{s['is_maxdd']:.1%} | OOS {s['oos_cagr']:.1%}/{s['oos_maxdd']:.1%}", flush=True)
pl.DataFrame(rows).write_parquet("out/f03.parquet")
