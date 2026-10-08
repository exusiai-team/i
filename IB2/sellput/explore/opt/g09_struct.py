"""G09：IWM 1 天流的结构（Δ × 宽度）在"同样尾部"下比较。

每个结构的 rf 取尾部上限：跳 −4.7%（VIX ≤ 30 时 2000 年以来最差）和 −8% 的到期损益公式亏损不超过 A 档现状
（按各结构的真实中位结构算，不合成净值）。再看 IS 回测（DD 超过 12.1% 时按比例降 rf 直到不超过）。
iwm_fri1 带周五 ts < 1 门槛。先单独换周五流、再单独换周一流，最后组合 IS 最好的两个；REP 样本外。
"""
from __future__ import annotations

import itertools

import numpy as np

from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import TIERS, base_trades, fmt, report, simulate, stream_trades

A = TIERS["A"]
TAIL_A = {"iwm_fri1": {g: A["iwm_fri1"] * gap_loss(med_struct("IWM", 4, 1, 0.20, 0.08), g) for g in (0.047, 0.08)},
          "iwm_mon1": {g: A["iwm_mon1"] * gap_loss(med_struct("IWM", 0, 1, 0.20, 0.08), g) for g in (0.047, 0.08)}}
WD = {"iwm_fri1": 4, "iwm_mon1": 0}
ENT = {"iwm_fri1": ts_ok, "iwm_mon1": None}


def cand(name, dl, w):
    s = med_struct("IWM", WD[name], 1, dl, w)
    rf = min(TAIL_A[name][g] / gap_loss(s, g) for g in (0.047, 0.08))
    return stream_trades("IWM", WD[name], 1, dl, w, None, 0.5, ENT[name]), rf


def run(over):
    streams = {}
    for n, rf in A.items():
        if n in over:
            streams[n] = over[n]
        else:
            streams[n] = (base_trades(n, entry={"iwm_fri1": ts_ok}), rf)
    return simulate(streams)[0]


def fit_dd(over, name, cap=0.121):
    """rf 过大导致 IS 回撤 > cap 时，按 0.9 倍逐步降。"""
    ts, rf = over[name]
    for _ in range(20):
        r = report(run({**over, name: (ts, rf)}))
        if r["IS_dd"] >= -cap:
            return rf, r
        rf *= 0.9
    return rf, r


if __name__ == "__main__":
    base = report(run({}))
    print(f"基线（A + 周五 ts<1）        {fmt(base)}")
    best = {}
    for name in ("iwm_fri1", "iwm_mon1"):
        res = []
        for dl, w in itertools.product((0.15, 0.20, 0.25, 0.30), (0.02, 0.04, 0.08)):
            ts, rf = cand(name, dl, w)
            rf, r = fit_dd({name: (ts, rf)}, name)
            res.append((r["IS"], dl, w, rf, r))
            print(f"{name} Δ{dl:.2f} 宽{w:.0%} rf {rf:5.1%}  {fmt(r)}", flush=True)
        res.sort(key=lambda x: -x[0])
        best[name] = res[0]
        print(f"  → IS 最好：Δ{res[0][1]:.2f} 宽{res[0][2]:.0%} rf {res[0][3]:.1%}\n")
    over = {n: (cand(n, b[1], b[2])[0], b[3]) for n, b in best.items()}
    r = report(run(over))
    print(f"两条都换成 IS 最好的结构       {fmt(r)}")
