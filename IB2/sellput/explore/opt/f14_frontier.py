"""F14：收益-回撤前沿。对每个回撤上限，成对爬山找最大 CAGR（约束：各段 CAGR 都 ≥ 计划 C 同段）。
候选流 = IWM 计划 C 两条 + 周一→周三 + SPXW/IWM/SPY 的稳定格子（S10）+ SPX 30 天核心。
sellput/README.md 参照点（整数张 $25k、无利息）：12.4% → 71.2%（计划 C）；21.7% → 79.8%（C8+W1 15）；28.9% → 106.1%（C10+W1 20）。
"""
from __future__ import annotations

import json
import random
import time

from f09_greedy import CAND, S, evaluate, fmt

FLOOR = {"P0": 0.56, "DEV": 0.69, "REP": 1.12}
SPECS = {
    "iwm_fri1": S("IWM", 4, 1, 0.20, 0.08, "hold"), "iwm_mon1": S("IWM", 0, 1, 0.20, 0.08, "hold"),
    "iwm_mon2": S("IWM", 0, 2, 0.20, 0.02, "hold"),
    "spy_thu6": S("SPY", 3, 6, 0.30, 0.02, "tp30"), "spy_fri5": S("SPY", 4, 5, 0.40, 0.02, "tp30"),
    "spy_fri8": S("SPY", 4, 8, 0.40, 0.02, "tp30"), "spy_wed4": S("SPY", 2, 4, 0.40, 0.02, "hold"),
    **{k: CAND[k] for k in ("spx_thu8", "spx_thu8_w", "spx_fri1_w", "spx_fri5", "iwm_thu4_w", "iwm_tue5", "spx_wed4_w", "spx_core30")},
}
NAMES = list(SPECS)
STEP = [0.02, 0.04, 0.08, 0.15]


def ev(w):
    return evaluate({n: (SPECS[n], rf) for n, rf in w.items() if rf > 0})


def climb(w, dd_cap, seed, budget=400):
    rnd = random.Random(seed)
    best = ev(w)
    ok = lambda r: r["dd"] >= -dd_cap and all(r[k] >= FLOOR[k] for k in FLOOR)
    if not ok(best):
        return w, None
    tried, stall = set(), 0
    while stall < budget:
        a, b = rnd.sample(NAMES, 2)
        t = dict(w)
        t[a] = round(min(max(t[a] + rnd.choice(STEP), 0), 0.8), 3)
        if rnd.random() < 0.7:
            t[b] = round(min(max(t[b] - rnd.choice(STEP), 0), 0.8), 3)
        key = tuple(sorted(t.items()))
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = ev(t)
        if ok(r) and r["cagr"] > best["cagr"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return w, best


def main():
    start = {n: 0.0 for n in NAMES}
    start.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1})
    out = {}
    w = start
    t0 = time.time()
    for cap in (0.124, 0.16, 0.217, 0.25, 0.289):
        w, best = climb(w, cap, seed=int(cap * 1000))
        if best is None:
            print(cap, "起点不满足约束")
            continue
        ws = {k: v for k, v in w.items() if v > 0}
        out[str(cap)] = {"w": ws, "cagr": best["cagr"], "dd": best["dd"], "P0": best["P0"], "DEV": best["DEV"], "REP": best["REP"]}
        print(f"回撤上限 {cap:.1%}: {fmt(best)}  {json.dumps(ws)}  [{time.time() - t0:.0f}s]", flush=True)
        best["eq"].write_parquet(f"out/f14_eq_{int(cap * 1000)}.parquet")
    json.dump(out, open("out/f14_frontier.json", "w"), indent=1)


if __name__ == "__main__":
    main()
