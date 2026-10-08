"""F05：核心规则 = 下跌日 & SPX>200日线 入场；比较 max_util（=全部亏满时的最坏损失）与每笔风险。"""
import polars as pl
from bt import portfolio
from books import cash_rate
from final import gen_trades, summary
from signals import spx_signals
SIG = {r["date"]: r for r in spx_signals().iter_rows(named=True)}
cfg = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}}
base = gen_trades(cfg)
rules = {"每天": lambda s: True, "下跌日": lambda s: (s["ret1"] or 0) < 0,
         "下跌日&MA200": lambda s: (s["ret1"] or 0) < 0 and (s["ma200"] or 0) > 0}
cr = cash_rate()
rows = []
for lab, f in rules.items():
    trs = [x for x in base if x.t0 in SIG and f(SIG[x.t0])]
    for x in trs: x.info = {"w": 1.0, "stream": "spx"}
    cal = sorted({d for x in base for d in x.dates})
    k = len(base) / len(trs)          # 入场少了就按比例放大每笔，保持平均在场风险可比
    for rf, mu in ((0.02, 0.3), (0.03, 0.4), (0.03, 0.6), (0.04, 0.6)):
        eq, _ = portfolio(trs, cal, rf * k, max_util=mu, cash_rate=cr)
        s = summary(eq); rows.append({"entry": lab, "rf": rf, "max_util": mu, **s})
        print(f"{lab:12s} n={len(trs):3d} rf={rf} max_util={mu} util {s['avg_util']:.2f}/{s['max_util_seen']:.2f} | ALL cagr {s['all_cagr']:.1%} dd {s['all_maxdd']:.1%} | IS {s['is_cagr']:.1%}/{s['is_maxdd']:.1%} | OOS {s['oos_cagr']:.1%}/{s['oos_maxdd']:.1%} | 月胜率 {s['all_pos_m']:.0%} 最差月 {s['all_worst_m']:.1%}", flush=True)
pl.DataFrame(rows).write_parquet("out/f05.parquet")
