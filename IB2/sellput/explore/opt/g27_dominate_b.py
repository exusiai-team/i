"""G27：找一个"每项指标都不差于 B"的档位。候选流 = C 的 IWM 流（宽 4%）+ B 的全部 SPY 流 + SPY 周五流宽 4% 的变体。
约束：周末组 / 周一组在跳空 2%–12% 每一档的到期损益亏损 ≤ B（中位结构，SPY 按与 IWM 同样的跌幅算，偏保守）；
     IS 回撤在 $25k 和 $1M 都不超过 B。目标：$1M 的 IS 年化（取整噪声小）。方法：成对爬山，多个起点。
门槛与现行一致：VIX ≤ 30、周五流 VIX/VIX3M < 1、多天流避开 FOMC。REP 只报告。"""
from __future__ import annotations

import random

import numpy as np

from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import fmt, report, simulate, stream_trades
from strategy import STREAMS as S2, fomc_ok

# name: (sym, wd, H, delta, width, tp)
CAND = {
    "iwm_fri1_w4": ("IWM", 4, 1, 0.20, 0.04, None), "spy_fri1_w": ("SPY", 4, 1, 0.40, 0.08, None),
    "spy_fri1_w4": ("SPY", 4, 1, 0.40, 0.04, None), "spy_fri5": ("SPY", 4, 5, 0.40, 0.02, 0.3),
    "iwm_mon1_w4": ("IWM", 0, 1, 0.20, 0.04, None), "iwm_mon2": ("IWM", 0, 2, 0.20, 0.02, None),
    "spy_thu6": ("SPY", 3, 6, 0.30, 0.02, 0.3), "spy_thu8": ("SPY", 3, 8, 0.30, 0.02, 0.3),
    "iwm_fri1": ("IWM", 4, 1, 0.20, 0.08, None), "iwm_mon1": ("IWM", 0, 1, 0.20, 0.08, None),
}
B = {"iwm_fri1": 0.72, "iwm_mon1": 0.666, "iwm_mon2": 0.144, "spy_fri1_w": 0.162, "spy_fri5": 0.135, "spy_thu6": 0.072, "spy_thu8": 0.018}
ORDER = ["iwm_fri1", "iwm_fri1_w4", "spy_fri1_w", "spy_fri1_w4", "spy_fri5", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "spy_thu6", "spy_thu8"]
G = np.linspace(0.02, 0.12, 51)
TR, CUR = {}, {}
for n, (sym, wd, H, dl, w, tp) in CAND.items():
    rule = (lambda x: lambda s: s["gain"] >= x)(tp) if tp else None
    gate = (lambda wd, H, n: lambda t0, p: (ts_ok(t0, p) if wd == 4 else True)
            and (H < 2 or fomc_ok(S2["iwm_mon2"], t0, p["E"])))(wd, H, n)
    TR[n] = stream_trades(sym, wd, H, dl, w, rule, 0.5, gate)
    s = med_struct(sym, wd, H, dl, w)
    CUR[n] = np.array([gap_loss(s, g) for g in G])
WKD = {n for n, c in CAND.items() if c[1] in (3, 4)}
MON = {n for n, c in CAND.items() if c[1] == 0}


def tails(w):
    wk = sum((rf * CUR[n] for n, rf in w.items() if n in WKD and rf > 0), np.zeros_like(G))
    mo = sum((rf * CUR[n] for n, rf in w.items() if n in MON and rf > 0), np.zeros_like(G))
    return wk, mo


def ev(w, notional):
    return report(simulate({n: (TR[n], w[n]) for n in ORDER if w.get(n, 0) > 0}, notional)[0])


BWK, BMO = tails(B)
B25, B1M = ev(B, 25_000), ev(B, 1_000_000)


def feasible(w):
    wk, mo = tails(w)
    return np.all(wk <= BWK + 1e-9) and np.all(mo <= BMO + 1e-9)


def dominates_is(r, b):
    """IS 段每项都不差于 B：年化、回撤、Sharpe、最差月。"""
    return (r["IS"] >= b["IS"] - 1e-9 and r["IS_dd"] >= b["IS_dd"] - 1e-9 and r["IS_sh"] >= b["IS_sh"] - 1e-9
            and r["IS_wm"] >= b["IS_wm"] - 1e-9)


def climb(start, seed, budget=200, strict=False):
    """strict=True：每一步都要在 $1M 和 $25k 上 IS 各项不差于 B，目标仍是 $1M 的 IS 年化。"""
    rnd = random.Random(seed)
    w = dict(start)
    cur = ev(w, 1_000_000)
    stall = 0
    names = list(CAND)
    while stall < budget:
        a, b = rnd.sample(names, 2)
        step = rnd.choice([0.01, 0.02, 0.04, 0.08])
        t = dict(w)
        t[a] = round(t.get(a, 0) + step, 3)
        t[b] = round(max(t.get(b, 0) - step * rnd.choice([0.0, 0.5, 1.0]), 0.0), 3)
        if not feasible(t):
            stall += 1
            continue
        r = ev(t, 1_000_000)
        ok1 = dominates_is(r, B1M) if strict else r["IS_dd"] >= B1M["IS_dd"] - 1e-9
        if ok1 and r["IS"] > cur["IS"] + 1e-4:
            r25 = ev(t, 25_000)
            ok2 = dominates_is(r25, B25) if strict else r25["IS_dd"] >= B25["IS_dd"] - 1e-9
            if ok2:
                w, cur, stall = t, r, 0
                continue
        stall += 1
    return w, cur


if __name__ == "__main__":
    print(f"B：$25k {fmt(B25)}\n   $1M  {fmt(B1M)}")
    C = {"iwm_fri1_w4": 0.60, "iwm_mon1_w4": 0.30, "iwm_mon2": 0.144, "spy_thu6": 0.072}
    starts = {"B": B, "C": C, "C+B的SPY流": {**C, "spy_fri1_w": 0.162, "spy_fri5": 0.135, "spy_thu8": 0.018},
              "B的IWM换宽4%": {**{k: v for k, v in B.items() if not k.startswith("iwm_") or k == "iwm_mon2"},
                              "iwm_fri1_w4": 0.36, "iwm_mon1_w4": 0.333}}
    best = None
    for lab, s in starts.items():
        s = {k: v for k, v in s.items()}
        if not feasible(s):
            print(f"起点 {lab} 不满足尾部约束，跳过")
            continue
        for seed in range(3):
            w, r = climb(s, seed)
            print(f"起点 {lab} 种子 {seed}：$1M IS {r['IS']:.1%}/{r['IS_dd']:.1%} 全段 {r['cagr']:.1%}/{r['dd']:.1%} | "
                  + "，".join(f"{k} {v:.3f}" for k, v in w.items() if v > 0), flush=True)
            if best is None or r["IS"] > best[1]["IS"]:
                best = (w, r)
    w = best[0]
    print("\n== IS 最好：" + "，".join(f"{k} {v:.3f}" for k, v in w.items() if v > 0))
    for lab, nt in (("$25k", 25_000), ("$100k", 100_000), ("$1M", 1_000_000)):
        print(f"   {lab:6s} 新 {fmt(ev(w, nt))}")
    wk, mo = tails(w)
    for g in (0.03, 0.047, 0.08):
        i = int(np.argmin(np.abs(G - g)))
        print(f"   跳 −{g:.1%}：周末 {-wk[i]:.0%}（B {-BWK[i]:.0%}） 周一 {-mo[i]:.0%}（B {-BMO[i]:.0%}）")
