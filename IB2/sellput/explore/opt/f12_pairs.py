"""F12：成对调整的爬山搜索（一条流加、另一条流减），目标：CAGR 最大，约束：回撤 ≤ 12.4%，各段 ≥ 计划 C。"""
import json, random, time
from f09_greedy import evaluate, fmt
from f10_search import NAMES, SPECS, FLOOR
DD = 0.124
STEP = [0.02, 0.04, 0.08, 0.15]
def ev(w): return evaluate({n: (SPECS[n], rf) for n, rf in w.items() if rf > 0})
def ok(r): return r["dd"] >= -DD and all(r[k] >= FLOOR[k] for k in FLOOR)
random.seed(7)
w = {n: 0.0 for n in NAMES}; w.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1})
best = ev(w); print("start", fmt(best), flush=True)
t0, tried, stall = time.time(), set(), 0
while stall < 250:
    a, b = random.sample(NAMES, 2); s1, s2 = random.choice(STEP), random.choice(STEP)
    trial = dict(w); trial[a] = round(min(max(trial[a] + s1, 0), 0.8), 3); trial[b] = round(min(max(trial[b] - s2, 0), 0.8), 3)
    key = tuple(sorted(trial.items()))
    if key in tried: stall += 1; continue
    tried.add(key)
    r = ev(trial)
    if ok(r) and r["cagr"] > best["cagr"] + 1e-4:
        w, best, stall = trial, r, 0
        print(f"  +{a} −{b}: {fmt(best)} {json.dumps({k: v for k, v in w.items() if v > 0})} [{time.time()-t0:.0f}s]", flush=True)
    else:
        stall += 1
print("\n最终：", json.dumps({k: v for k, v in w.items() if v > 0})); print(fmt(best))
json.dump({k: v for k, v in w.items() if v > 0}, open("out/f12_weights.json", "w")); best["eq"].write_parquet("out/f12_eq.parquet")
