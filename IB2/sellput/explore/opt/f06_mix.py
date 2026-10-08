"""F06：账户级组合——SPX 核心（下跌日&MA200）+ TLT 卖 call 价差（+ 可选 VIX），权重只看 IS。"""
import polars as pl
from final import run, summary
SPX = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}}
TLTC = {"sym": "TLT", "max_dte": 50, "spec": {"dte": 21, "lo": 18, "hi": 24, "call": (0.15, 0.08)}, "rule": {}}
VIX = {"sym": "VIX", "spec": {"dte": 60, "lo": 53, "hi": 75, "call": (0.4, 0.5)}, "rule": {"tp": 0.75, "exit_dte": 2}}
MIX = {
    "SPX": {"spx": {"cfg": SPX, "w": 1.0, "entry": "down_ma200"}},
    "SPX70+TLT30": {"spx": {"cfg": SPX, "w": 0.7, "entry": "down_ma200"}, "tlt": {"cfg": TLTC, "w": 0.3}},
    "SPX50+TLT50": {"spx": {"cfg": SPX, "w": 0.5, "entry": "down_ma200"}, "tlt": {"cfg": TLTC, "w": 0.5}},
    "SPX60+TLT30+VIX10": {"spx": {"cfg": SPX, "w": 0.6, "entry": "down_ma200"}, "tlt": {"cfg": TLTC, "w": 0.3}, "vix": {"cfg": VIX, "w": 0.1}},
}
rows = []
for lab, st in MIX.items():
    for rf, mu in ((0.03, 0.4), (0.04, 0.5), (0.05, 0.6)):
        for slip in (0.5, 1.0):
            eq, _ = run(st, rf, max_util=mu, slip=slip)
            s = summary(eq); rows.append({"mix": lab, "rf": rf, "mu": mu, "slip": slip, **s})
            print(f"{lab:18s} rf={rf} mu={mu} slip={slip} util {s['avg_util']:.2f} | ALL cagr {s['all_cagr']:.1%} dd {s['all_maxdd']:.1%} | IS {s['is_cagr']:.1%}/{s['is_maxdd']:.1%} | OOS {s['oos_cagr']:.1%}/{s['oos_maxdd']:.1%} | 月胜 {s['all_pos_m']:.0%} 最差月 {s['all_worst_m']:.1%}", flush=True)
pl.DataFrame(rows).write_parquet("out/f06.parquet")
