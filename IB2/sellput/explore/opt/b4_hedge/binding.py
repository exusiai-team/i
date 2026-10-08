"""哪个尾部情景在 B3 里削单（README 口径 $100k slip 0.5）。"""
import sys, math
from collections import Counter
import numpy as np
sys.path.insert(0, "../b3"); sys.path.insert(0, "..")
import select_k as SK, strategy as S, tail
env = SK.Env(); caps = S.TAIL_CAP["B3"]
tr = env.trades("readme", 0.5, 1.14)
by = {}
for x in tr: by.setdefault(x.t0, []).append(x)
eq = 100_000.0; opened = []; binding = Counter(); cuts = 0
for t in env.cal:
    pnl = 0.0; keep = []
    for x, u, k in opened:
        while k < len(x.dates) and x.dates[k] <= t: pnl += u * x.pnl[k]; k += 1
        if k < len(x.dates): keep.append((x, u, k))
    opened = keep; used = sum(u * x.risk for x, u, _ in opened)
    dc = caps.get(t.weekday()); todays = by.get(t, [])
    if dc and todays:
        sh = tail.shocked({s: env.spot[s][t] for s in ("IWM", "SPY")}, S.TAIL_SCEN)
        book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in x.legs], z[env.sym[x.info["stream"]]]) for x, u, _ in opened) for z in sh]
    for x in todays:
        u = math.floor(0.1 * x.info["w"] * eq / x.risk)
        if u * x.risk > eq - used: u = math.floor((eq - used) / x.risk)
        if dc:
            pay = [tail.unit_payoff([(l.strike, l.qty) for l in x.legs], z[env.sym[x.info["stream"]]]) for z in sh]
            lims = [(math.floor((c * eq + b) / -p + 1e-9) if p < 0 else 10**9) for p, b, c in zip(pay, book, dc)]
            v = max(min([u] + lims), 0)
            if v < u:
                cuts += 1; j = int(np.argmin(lims)); binding[(t.weekday(), S.TAIL_SCEN[j])] += 1
            u = v
            book = [b + u * p for b, p in zip(book, pay)]
        if u <= 0: continue
        pnl += u * x.pnl[0]; used += u * x.risk
        if len(x.dates) > 1: opened.append((x, u, 1))
    eq += pnl
print("cuts", cuts)
for k, v in binding.most_common(): print(k, v)
