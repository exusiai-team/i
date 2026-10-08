"""F15：只用 P0+DEV（≤2025-09-24）选权重，REP（2025-09-25→）当样本外检验。前沿每个回撤上限各做一次。"""
import json, random, time
from datetime import date
from bt import stats
from f09_greedy import evaluate
from f14_frontier import SPECS, NAMES, STEP
CUT = date(2025, 9, 24)
def ev(w):
    r = evaluate({n: (SPECS[n], rf) for n, rf in w.items() if rf > 0})
    eq = r["eq"]
    s_in = stats(eq, None, CUT); s_out = stats(eq, date(2025, 9, 25), None)
    return {"in_cagr": s_in["cagr"], "in_dd": s_in["maxdd"], "P0": r["P0"], "DEV": r["DEV"], "out_cagr": s_out["cagr"], "out_dd": s_out["maxdd"],
            "all_cagr": r["cagr"], "all_dd": r["dd"]}
PC_IN = {"P0": 0.56, "DEV": 0.69}          # 计划 C 的 P0 / DEV（选参只看这两段）
def climb(w, cap, seed, budget=400):
    rnd = random.Random(seed); best = ev(w)
    ok = lambda r: r["in_dd"] >= -cap and r["P0"] >= PC_IN["P0"] and r["DEV"] >= PC_IN["DEV"]
    tried, stall = set(), 0
    while stall < budget:
        a, b = rnd.sample(NAMES, 2); t = dict(w)
        t[a] = round(min(max(t[a] + rnd.choice(STEP), 0), 0.8), 3)
        if rnd.random() < 0.7: t[b] = round(min(max(t[b] - rnd.choice(STEP), 0), 0.8), 3)
        key = tuple(sorted(t.items()))
        if key in tried: stall += 1; continue
        tried.add(key); r = ev(t)
        if ok(r) and r["in_cagr"] > best["in_cagr"] + 1e-4: w, best, stall = t, r, 0
        else: stall += 1
    return w, best
w = {n: 0.0 for n in NAMES}; w.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7})
base = ev(w)
print(f"计划 C：选参段 {base['in_cagr']:.0%}/{base['in_dd']:.1%} | 样本外 REP {base['out_cagr']:.0%}/{base['out_dd']:.1%}")
out = {}
for cap in (0.124, 0.16, 0.217, 0.289):
    w, b = climb(w, cap, int(cap * 1000))
    ws = {k: v for k, v in w.items() if v > 0}; out[str(cap)] = {"w": ws, **b}
    print(f"选参回撤上限 {cap:.1%}: 选参段 CAGR {b['in_cagr']:.0%} DD {b['in_dd']:.1%} | 样本外 REP CAGR {b['out_cagr']:.0%} DD {b['out_dd']:.1%} | 全段 {b['all_cagr']:.0%}/{b['all_dd']:.1%} | {json.dumps(ws)}", flush=True)
json.dump(out, open("out/f15_holdout.json", "w"), indent=1)
