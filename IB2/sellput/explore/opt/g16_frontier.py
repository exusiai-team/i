"""G16：在"尾部处处不差 + IS 回撤不超过现档"的约束下，重新分配 IWM / SPY put 流的风险预算（IS 选，REP 样本外）。

候选流：现档的流 + G14 里 IS 稳健（P0、DEV > 0，IS t > 2）的 put 格子，每个 (标的, 开仓星期, H) 取 IS t 最高的 2 个；持有到期
（现档 SPY 多天流保留止盈 30%）。周五开的流带 ts < 1 门槛。
尾部约束（到期损益公式，真实中位结构，SPY 按与 IWM 同样的跌幅算，偏保守）：
  周末组 = 跨周末的流（周五开；周四开 H ≥ 2；周三开 H ≥ 3），周一夜组 = 周一晚上还在场的流（周一开；周五开 H ≥ 2；周四开 H ≥ 3；周三开 H ≥ 4）；
  任意跳空 2%–12%，两组的 Σ rf × 亏损 都 ≤ 现档。
目标：IS CAGR（小数张数、无利息，避免 $25k 取整噪声）。方法：成对爬山（一条加、一条减），多个随机种子。
用法：python g16_frontier.py A|B
"""
from __future__ import annotations

import random
import sys

import numpy as np
import polars as pl

from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import STREAMS, TIERS, fmt, report, simulate, stream_trades

G = np.linspace(0.02, 0.12, 51)


def groups(wd, H):
    wk = wd == 4 or (wd == 3 and H >= 2) or (wd == 2 and H >= 3)
    mn = wd == 0 or (wd == 4 and H >= 2) or (wd == 3 and H >= 3) or (wd == 2 and H >= 4)
    return wk, mn


def candidates():
    c = pl.read_parquet("out/g14_cells.parquet").filter(pl.col("right") == "P")
    rb = c.filter((pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("t_is") > 2) & (pl.col("P0_n") >= 10))
    top = rb.sort("t_is", descending=True).group_by("sym", "wd", "H", maintain_order=True).head(2)
    out = {}
    for n, (sym, wd, H, dl, w, tp) in STREAMS.items():
        out[n] = (sym, wd, H, dl, w, tp)
    for r in top.iter_rows(named=True):
        key = (r["sym"], r["wd"], r["H"], r["delta"], r["width"], None)
        if key not in out.values():
            out[f"{r['sym'].lower()}_wd{r['wd']}_h{r['H']}_d{int(r['delta'] * 100)}_w{int(r['width'] * 100)}"] = key
    return out


CAND = candidates()
TR, CURVE = {}, {}
for n, (sym, wd, H, dl, w, tp) in CAND.items():
    rule = (lambda x: lambda s: s["gain"] >= x)(tp) if tp is not None else None
    TR[n] = stream_trades(sym, wd, H, dl, w, rule, 0.5, ts_ok if wd == 4 else None)
    s = med_struct(sym, wd, H, dl, w)
    CURVE[n] = np.array([gap_loss(s, g) for g in G])


def tail(wts):
    wk = sum(rf * CURVE[n] for n, rf in wts.items() if rf > 0 and groups(CAND[n][1], CAND[n][2])[0])
    mn = sum(rf * CURVE[n] for n, rf in wts.items() if rf > 0 and groups(CAND[n][1], CAND[n][2])[1])
    return np.asarray(wk + 0 * G), np.asarray(mn + 0 * G)


def evaluate(wts, notional=None):
    order = [n for n in CAND if wts.get(n, 0) > 0]
    return report(simulate({n: (TR[n], wts[n]) for n in order}, notional)[0])


def main():
    tier = sys.argv[1] if len(sys.argv) > 1 else "A"
    w0 = {n: TIERS[tier].get(n, 0.0) for n in CAND}
    wk0, mn0 = tail(w0)
    base = evaluate(w0)
    cap = base["IS_dd"] - 1e-9
    print(f"候选流 {len(CAND)} 条；现档（小数张数）{fmt(base)}")
    ok = lambda w: (lambda wk, mn: np.all(wk <= wk0 + 1e-9) and np.all(mn <= mn0 + 1e-9))(*tail(w))
    names = list(CAND)
    best_w, best = dict(w0), base
    for seed in range(4):
        rnd = random.Random(seed)
        w, cur = dict(w0), base
        stall = 0
        while stall < 150:
            a, b = rnd.sample(names, 2)
            step = rnd.choice([0.01, 0.02, 0.05, 0.10])
            t = dict(w)
            t[a] = round(t[a] + step, 3)
            t[b] = round(max(t[b] - step * rnd.choice([0.5, 1.0, 2.0]), 0.0), 3)
            if not ok(t):
                stall += 1
                continue
            r = evaluate(t)
            if r["IS_dd"] >= cap and r["IS"] > cur["IS"] + 1e-4:
                w, cur, stall = t, r, 0
            else:
                stall += 1
        print(f"种子 {seed}：{fmt(cur)}  " + "，".join(f"{n} {v:.0%}" for n, v in w.items() if v > 0), flush=True)
        if cur["IS"] > best["IS"]:
            best_w, best = w, cur
    print("\n== IS 最好的权重：" + "，".join(f"{n} {v:.1%}" for n, v in best_w.items() if v > 0))
    for lab, notional in (("小数张数", None), ("$25k 整数张", 25_000), ("$100k", 100_000), ("$1M", 1_000_000)):
        print(f"   {lab:10s} 现档 {fmt(evaluate(w0, notional))}")
        print(f"   {lab:10s} 新   {fmt(evaluate(best_w, notional))}")
    wk, mn = tail(best_w)
    for g in (0.03, 0.047, 0.08):
        i = int(np.argmin(np.abs(G - g)))
        print(f"   跳 −{g:.1%}：周末 现档 {-wk0[i]:.0%} 新 {-wk[i]:.0%} | 周一夜 现档 {-mn0[i]:.0%} 新 {-mn[i]:.0%}")


if __name__ == "__main__":
    main()
