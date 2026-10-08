"""F16：定稿档位的可执行性——整数张（$25k/$100k/$1M）、无利息（sellput/README 同口径）、对手价。"""
import json
import polars as pl
from bt import portfolio, stats
from books import cash_rate
from final import gen_trades, ENTRY, _sig, summary
from f09_greedy import SEG
from f14_frontier import SPECS
h = json.load(open("out/f15_holdout.json"))
TIERS = {
    "稳健 A：计划C + IWM周一→周三": {"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1},
    "稳健 A'（样本外选参）": h["0.124"]["w"],
    "进取 B（样本外选参 21.7%）": h["0.217"]["w"],
}
def run_tier(w, slip=0.5, notional=None, interest=False):
    trs = []
    for n, rf in w.items():
        spec = SPECS[n]; f = ENTRY[spec["entry"]]
        for x in gen_trades(spec["cfg"], slip):
            if x.t0 in _sig() and f(_sig()[x.t0]):
                x.info = {"w": rf / 0.1, "stream": n}; trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=cash_rate() if interest else None, integer_notional=notional)
    if notional: eq = eq.with_columns(pl.col("equity") / notional)
    s = summary(eq); seg = {k: stats(eq, a, z).get("cagr", float("nan")) for k, a, z in SEG}
    return s, seg, sum(1 for _, u in done if u > 0)
for lab, w in TIERS.items():
    print(f"== {lab}: {json.dumps(w)}")
    for desc, kw in (("小数张 含利息", {"interest": True}), ("小数张 无利息", {}), ("整数张 $25k 无利息", {"notional": 25_000}),
                     ("整数张 $100k 无利息", {"notional": 100_000}), ("整数张 $1M 无利息", {"notional": 1_000_000}),
                     ("对手价 整数张 $100k 无利息", {"notional": 100_000, "slip": 1.0}), ("对手价 整数张 $1M 无利息", {"notional": 1_000_000, "slip": 1.0})):
        s, seg, n = run_tier(w, **kw)
        print(f"   {desc:22s} CAGR {s['all_cagr']:.1%} DD {s['all_maxdd']:.1%} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%} | 最差月 {s['all_worst_m']:.1%} | 月胜率 {s['all_pos_m']:.0%} | 成交 {n}", flush=True)
