"""F11：坐标搜索目标 = min(P0, DEV, REP 的 CAGR) / |全段最大回撤|；再整体缩放到回撤 ≈ 12.4%。"""
import json, time
from f09_greedy import evaluate, fmt
from f10_search import NAMES, SPECS
LEVELS = [0.0, 0.02, 0.04, 0.06, 0.08, 0.12, 0.16, 0.2, 0.3, 0.45, 0.6, 0.7]
def ev(w):
    return evaluate({n: (SPECS[n], rf) for n, rf in w.items() if rf > 0})
def score(r):
    return min(r["P0"], r["DEV"], r["REP"]) / max(-r["dd"], 0.01)
w = {n: 0.0 for n in NAMES}; w.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1})
best = ev(w); print("start", fmt(best), f"score {score(best):.2f}", flush=True)
t0 = time.time()
for sweep in range(4):
    improved = False
    for n in NAMES:
        for lv in LEVELS:
            if lv == w[n]: continue
            trial = {**w, n: lv}
            if sum(trial.values()) == 0: continue
            r = ev(trial)
            if score(r) > score(best) + 1e-6:
                w, best, improved = trial, r, True
                print(f"  sweep{sweep} {n}={lv}: {fmt(best)} score {score(best):.2f} [{time.time()-t0:.0f}s]", flush=True)
    if not improved: break
print("\n比例最优权重：", json.dumps({k: v for k, v in w.items() if v > 0}), fmt(best))
json.dump({k: v for k, v in w.items() if v > 0}, open("out/f11_weights.json", "w"))
print("\n整体缩放：")
for k in (0.6, 0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0):
    ww = {n: min(v * k, 0.9) for n, v in w.items() if v > 0}
    r = ev(ww); print(f"  ×{k}: {fmt(r)} 合计单笔 {sum(ww.values()):.2f}", flush=True)
