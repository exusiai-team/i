"""F10：各收益流单笔风险的坐标搜索。目标：全段 CAGR 最大；约束：最大回撤 ≤ 12.4%，且 P0/DEV/REP 各段 CAGR ≥ 计划 C。

计划 C（本引擎复现、含现金利息）：76.6% / −12.5%，P0 56% / DEV 69% / REP 112%。
"""
from __future__ import annotations

import json
import time

from f09_greedy import CAND, BASE, evaluate, fmt

LEVELS = [0.0, 0.03, 0.05, 0.08, 0.12, 0.16, 0.2, 0.3, 0.45, 0.6, 0.7]
DD_MAX = 0.124
FLOOR = {"P0": 0.56, "DEV": 0.69, "REP": 1.12}
NAMES = ["iwm_fri1", "iwm_mon1", "iwm_mon2", "spx_thu8_w", "spx_thu8", "spx_fri5", "iwm_thu4_w", "spx_fri1_w", "spx_wed4_w",
         "iwm_tue5", "spx_core30", "tlt_call21"]
SPECS = {**{k: v[0] for k, v in BASE.items()}, **CAND}


def score(r):
    ok = r["dd"] >= -DD_MAX and all(r[k] >= FLOOR[k] for k in FLOOR)
    return (1 if ok else 0, r["cagr"] if ok else -1 + r["cagr"] / 10)


def ev(w):
    return evaluate({n: (SPECS[n], rf) for n, rf in w.items() if rf > 0})


def main():
    w = {n: 0.0 for n in NAMES}
    w.update({"iwm_fri1": 0.7, "iwm_mon1": 0.7, "iwm_mon2": 0.1})
    best = ev(w)
    print("start", fmt(best), flush=True)
    t0 = time.time()
    for sweep in range(3):
        improved = False
        for n in NAMES:
            for lv in LEVELS:
                if lv == w[n]:
                    continue
                trial = {**w, n: lv}
                r = ev(trial)
                if score(r) > score(best):
                    w, best, improved = trial, r, True
                    print(f"  sweep{sweep} {n}={lv}: {fmt(best)}  [{time.time() - t0:.0f}s]", flush=True)
        if not improved:
            break
    print("\n最终权重（单笔最大亏损占权益）：", json.dumps({k: v for k, v in w.items() if v > 0}))
    print(fmt(best))
    best["eq"].write_parquet("out/f10_eq.parquet")
    json.dump({k: v for k, v in w.items() if v > 0}, open("out/f10_weights.json", "w"))


if __name__ == "__main__":
    main()
