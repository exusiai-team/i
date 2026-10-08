"""F13：计划 C + IWM 周一→周三 的稳健性：整数张（$25k/$100k）、对手价、无利息、新流参数邻域。"""
from datetime import date
import polars as pl
from bt import portfolio, stats
from books import cash_rate
from final import gen_trades, ENTRY, _sig, summary
from f09_greedy import S, SEG

def trades_for(streams, slip=0.5):
    out = []
    for name, (spec, rf) in streams.items():
        f = ENTRY[spec["entry"]]
        for x in gen_trades(spec["cfg"], slip):
            if x.t0 in _sig() and f(_sig()[x.t0]):
                x.info = {"w": rf / 0.1, "stream": name}; out.append(x)
    return out

def show(lab, streams, slip=0.5, notional=None, interest=True):
    trs = trades_for(streams, slip)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=cash_rate() if interest else None, integer_notional=notional)
    if notional: eq = eq.with_columns(pl.col("equity") / notional)
    s = summary(eq); seg = {n: stats(eq, a, z).get("cagr", float("nan")) for n, a, z in SEG}
    n = sum(1 for _, u in done if u > 0)
    print(f"{lab:44s} | CAGR {s['all_cagr']:.1%} DD {s['all_maxdd']:.1%} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%} | 最差月 {s['all_worst_m']:.1%} | 笔数 {n}", flush=True)

PC = {"iwm_fri1": (S("IWM", 4, 1, 0.20, 0.08, "hold"), 0.7), "iwm_mon1": (S("IWM", 0, 1, 0.20, 0.08, "hold"), 0.7)}
NEW = {**PC, "iwm_mon2": (S("IWM", 0, 2, 0.20, 0.02, "hold"), 0.1)}
print("== 口径对照（sellput/README 计划 C：71.2%/−12.4% 整数张 $25k 无利息；对手价 67.5%/−12.3%）==")
for lab, st in (("计划C", PC), ("计划C + 周一→周三", NEW)):
    show(f"{lab} 小数张 含利息", st)
    show(f"{lab} 小数张 无利息", st, interest=False)
    show(f"{lab} 整数张 $25k 无利息", st, notional=25_000, interest=False)
    show(f"{lab} 整数张 $100k 无利息", st, notional=100_000, interest=False)
    show(f"{lab} 对手价 整数张 $25k 无利息", st, slip=1.0, notional=25_000, interest=False)
print("\n== 新流（周一→周三）参数邻域：叠加在计划 C 上，小数张含利息 ==")
for d in (0.10, 0.15, 0.20, 0.25, 0.30):
    for wdt in (0.01, 0.02, 0.04):
        for rf in (0.05, 0.1):
            show(f"  mon2 {d:.2f}Δ/{wdt:.0%} rf={rf}", {**PC, "m2": (S("IWM", 0, 2, d, wdt, "hold"), rf)})
