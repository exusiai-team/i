"""F04：入场频率——每个下跌日 vs 每周第一个下跌日（每笔风险 ×5，平均在场风险相当）。整数张检验。"""
import polars as pl
from bt import portfolio
from books import cash_rate
from final import gen_trades, summary
from signals import spx_signals
SIG = {r["date"]: r for r in spx_signals().iter_rows(named=True)}
cfg = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}}
base = [x for x in gen_trades(cfg) if x.t0 in SIG and (SIG[x.t0]["ret1"] or 0) < 0]
seen, weekly = set(), []
for x in sorted(base, key=lambda x: x.t0):
    wk = x.t0.isocalendar()[:2]
    if wk not in seen:
        seen.add(wk); weekly.append(x)
cr = cash_rate()
for x in base: x.info = {"w": 1.0, "stream": "spx"}
cal = sorted({d for x in base for d in x.dates})
for label, trs, mult in (("每个下跌日", base, 2), ("每周首个下跌日", weekly, 2 * len(base) / len(weekly))):
    for rf in (0.02, 0.03):
        for notional in (None, 1_000_000, 3_000_000):
            eq, done = portfolio(trs, cal, rf * mult, max_util=0.6, cash_rate=cr, integer_notional=notional)
            if notional: eq = eq.with_columns(pl.col("equity") / notional)
            s = summary(eq)
            n_tr = sum(1 for _, u in done if u > 0)
            print(f"{label:10s} rf={rf} 每笔={rf*mult:.3f} {'分数张' if not notional else f'整数张 ${notional/1e6:.0f}M':10s} 成交 {n_tr:4d} 笔 | ALL cagr {s['all_cagr']:.1%} dd {s['all_maxdd']:.1%} | IS {s['is_cagr']:.1%}/{s['is_maxdd']:.1%} OOS {s['oos_cagr']:.1%}/{s['oos_maxdd']:.1%}", flush=True)
