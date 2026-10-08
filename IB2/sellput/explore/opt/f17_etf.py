"""F17：只用 IWM + SPY（小账户可整数张）的前沿；P0+DEV 选权重、REP 样本外；再按整数张 $25k/$100k 复核。"""
import json, random
from datetime import date
import polars as pl
from bt import portfolio, stats
from books import cash_rate
from final import gen_trades, ENTRY, _sig, summary
from f09_greedy import S, SEG
SPECS = {
    "iwm_fri1": S("IWM", 4, 1, 0.20, 0.08, "hold"), "iwm_mon1": S("IWM", 0, 1, 0.20, 0.08, "hold"), "iwm_mon2": S("IWM", 0, 2, 0.20, 0.02, "hold"),
    "iwm_thu4_w": S("IWM", 3, 4, 0.30, 0.04, "hold"), "iwm_tue5": S("IWM", 1, 5, 0.30, 0.04, "tp30"),
    "spy_fri1_w": S("SPY", 4, 1, 0.40, 0.08, "hold"), "spy_fri5": S("SPY", 4, 5, 0.40, 0.02, "tp30"), "spy_fri8": S("SPY", 4, 8, 0.40, 0.02, "tp30"),
    "spy_thu6": S("SPY", 3, 6, 0.30, 0.02, "tp30"), "spy_thu8": S("SPY", 3, 8, 0.30, 0.02, "tp30"), "spy_wed4": S("SPY", 2, 4, 0.40, 0.02, "hold"),
}
NAMES = list(SPECS); STEP = [0.02, 0.04, 0.08, 0.15]; CUT = date(2025, 9, 24)
_T = {}
def trades(n):
    if n not in _T:
        spec = SPECS[n]; f = ENTRY[spec["entry"]]
        _T[n] = [x for x in gen_trades(spec["cfg"]) if x.t0 in _sig() and f(_sig()[x.t0])]
    return _T[n]
def sim(w, notional=None, interest=True, slip=0.5):
    trs = []
    for n, rf in w.items():
        if rf <= 0: continue
        src = trades(n) if slip == 0.5 else [x for x in gen_trades(SPECS[n]["cfg"], slip) if x.t0 in _sig() and ENTRY[SPECS[n]["entry"]](_sig()[x.t0])]
        for x in src:
            x.info = {"w": rf / 0.1, "stream": n}; trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=cash_rate() if interest else None, integer_notional=notional)
    if notional: eq = eq.with_columns(pl.col("equity") / notional)
    return eq
def ev(w):
    eq = sim(w); a = stats(eq, None, CUT); b = stats(eq, date(2025, 9, 25), None)
    seg = {k: stats(eq, x, z).get("cagr", float("nan")) for k, x, z in SEG}
    return {"in_cagr": a["cagr"], "in_dd": a["maxdd"], "out_cagr": b["cagr"], "out_dd": b["maxdd"], **seg}
def climb(w, cap, seed, budget=400):
    rnd = random.Random(seed); best = ev(w)
    ok = lambda r: r["in_dd"] >= -cap and r["P0"] >= 0.56 and r["DEV"] >= 0.69
    tried, stall = set(), 0
    while stall < budget:
        a, b = rnd.sample(NAMES, 2); t = dict(w)
        t[a] = round(min(max(t[a] + rnd.choice(STEP), 0), 0.8), 3)
        if rnd.random() < 0.7: t[b] = round(min(max(t[b] - rnd.choice(STEP), 0), 0.8), 3)
        k = tuple(sorted(t.items()))
        if k in tried: stall += 1; continue
        tried.add(k); r = ev(t)
        if ok(r) and r["in_cagr"] > best["in_cagr"] + 1e-4: w, best, stall = t, r, 0
        else: stall += 1
    return w, best
w = {n: 0.0 for n in NAMES}; w.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1})
res = {}
for cap in (0.124, 0.16, 0.217, 0.289):
    w, b = climb(w, cap, int(cap * 1000))
    ws = {k: v for k, v in w.items() if v > 0}; res[str(cap)] = ws
    print(f"\n选参回撤上限 {cap:.1%}: 选参段 {b['in_cagr']:.0%}/{b['in_dd']:.1%} | 样本外 REP {b['out_cagr']:.0%}/{b['out_dd']:.1%} | {json.dumps(ws)}", flush=True)
    for desc, kw in (("整数张 $25k 无利息", {"notional": 25_000, "interest": False}), ("整数张 $100k 无利息", {"notional": 100_000, "interest": False}),
                     ("对手价 整数张 $25k 无利息", {"notional": 25_000, "interest": False, "slip": 1.0})):
        eq = sim(ws, **kw); s = summary(eq); seg = {k: stats(eq, x, z).get("cagr", float("nan")) for k, x, z in SEG}
        print(f"    {desc:20s} CAGR {s['all_cagr']:.1%} DD {s['all_maxdd']:.1%} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%} | 最差月 {s['all_worst_m']:.1%} 月胜率 {s['all_pos_m']:.0%}", flush=True)
json.dump(res, open("out/f17_etf.json", "w"), indent=1)
