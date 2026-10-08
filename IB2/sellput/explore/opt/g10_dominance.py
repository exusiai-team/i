"""G10：IWM 1 天流换结构，但要求"尾部处处不差"——任意跳空幅度 g ∈ [0, 12%]，
新结构的到期损益公式亏损（rf × 每笔按最大亏损归一的亏损，真实中位结构）≤ A 档现状。
（g < 2% 不约束：离行权价几个基点的小亏不是尾部。）
满足这个约束的 rf 上限 = min_g  L_A(g) / L_new(g)。这样不会靠"样本期没出现 −3% 跳空"占便宜（G09 的陷阱）。
再看 IS 回测（周五带 ts < 1 门槛），IS 选、REP 样本外。
"""
from __future__ import annotations

import itertools

import numpy as np

from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import TIERS, base_trades, fmt, report, simulate, stream_trades

A = TIERS["A"]
WD = {"iwm_fri1": 4, "iwm_mon1": 0}
ENT = {"iwm_fri1": ts_ok, "iwm_mon1": None}
G = np.linspace(0.02, 0.12, 201)     # 尾部区间：跳空 ≥ 2%（行权价附近几个基点的小亏不算尾部）
SA = {n: med_struct("IWM", WD[n], 1, 0.20, 0.08) for n in WD}


def rf_dom(name, s):
    la = np.array([A[name] * gap_loss(SA[name], g) for g in G])
    ln = np.array([gap_loss(s, g) for g in G])
    m = ln > 1e-9
    return float(np.min(la[m] / ln[m])) if m.any() else np.inf


def run(over):
    streams = {n: over.get(n, (base_trades(n, entry={"iwm_fri1": ts_ok}), rf)) for n, rf in A.items()}
    return report(simulate(streams)[0])


if __name__ == "__main__":
    print(f"基线（A + 周五 ts<1）              {fmt(run({}))}")
    best = {}
    for name in ("iwm_fri1", "iwm_mon1"):
        res = []
        for dl, w in itertools.product((0.15, 0.20, 0.25, 0.30), (0.01, 0.02, 0.04, 0.08)):
            s = med_struct("IWM", WD[name], 1, dl, w)
            rf = rf_dom(name, s)
            ts = stream_trades("IWM", WD[name], 1, dl, w, None, 0.5, ENT[name])
            r = run({name: (ts, rf)})
            res.append((r["IS"] if r["IS_dd"] >= -0.121 else -1, dl, w, rf, r))
            print(f"{name} Δ{dl:.2f} 宽{w:.0%} 价外{s[0]:.2%} rf {rf:5.1%}  {fmt(r)}", flush=True)
        res.sort(key=lambda x: -x[0])
        best[name] = res[0]
        print(f"  → IS 最好（IS 回撤 ≤ 12.1%）：Δ{res[0][1]:.2f} 宽{res[0][2]:.0%} rf {res[0][3]:.1%}\n")
    over = {n: (stream_trades("IWM", WD[n], 1, b[1], b[2], None, 0.5, ENT[n]), b[3]) for n, b in best.items()}
    print(f"两条都换成 IS 最好的结构              {fmt(run(over))}")
