"""B4 vs B4L：去掉 B4 $25k slip0.5 三段最深回撤窗口内开仓的交易后重跑 + 分年收益。
窗口定义同 opt/b7_research/frontier._episodes（笔记 2026-09-30-b4-idle-day-conditional-streams 只说"三段回撤窗口"，
未给日期；其引用的 b7 约定 = 基线权益曲线上"创新高→恢复"一段里谷底最深的前 3 段，窗口 = [前一日高点日, 谷底日]）。
另给扩展窗口 [高点日, 恢复日]（含回升段）。窗口取自 B4 $25k，同一批窗口用于两档、两种资金。
输出 out/episodes.csv、out/episodes_by_year.csv。"""
from __future__ import annotations
import csv
import numpy as np
import polars as pl
from lib import trades, tier_defs, metrics, CAL, SPOT, S, Gates, tail, OUT

def eqrun(tier, cap, drop=()):
    defs, w = tier_defs(tier)
    tr, sym = trades(defs, w, 0.5, Gates())
    n0 = len(tr)
    tr = [x for x in tr if not any(a <= x.t0 <= b for a, b in drop)]
    eq, done, cut = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, S.tail_scen(tier), S.TAIL_CAP[tier])
    return eq.with_columns(pl.col("equity") / cap), n0 - len(tr)


def episodes(dates, v, top=3):
    peak = np.maximum.accumulate(v)
    dd = v / peak - 1
    eps, i = [], 0
    while i < len(v):
        if dd[i] < 0:
            j = i
            while j < len(v) and dd[j] < 0:
                j += 1
            t = i + int(dd[i:j].argmin())
            eps.append((dates[max(i - 1, 0)], dates[t], dates[min(j, len(v) - 1)], float(dd[t])))
            i = j
        else:
            i += 1
    return sorted(eps, key=lambda e: e[3])[:top]


def by_year(eq):
    y = eq.group_by(pl.col("date").dt.year().alias("y"), maintain_order=True).agg(pl.col("equity").last())
    v = np.concatenate([[1.0], y["equity"].to_numpy()])
    return {int(a): float(b) for a, b in zip(y["y"], v[1:] / v[:-1] - 1)}


def main():
    base, _ = eqrun("B4", 25_000)
    eps = episodes(base["date"].to_list(), base["equity"].to_numpy())
    print("B4 $25k episodes (peak, trough, recovery, dd):", [(str(a), str(b), str(c), round(d, 4)) for a, b, c, d in eps])
    wins = {"none": (), "peak_trough": tuple((a, b) for a, b, c, d in eps), "peak_recovery": tuple((a, c) for a, b, c, d in eps)}
    rows = []
    for cap in (25_000, 1_000_000):
        for wn, win in wins.items():
            for tier in ("B4", "B4L"):
                eq, nd = eqrun(tier, cap, win)
                m = metrics(eq)
                rows.append(dict(capital=cap, window=wn, tier=tier, dropped=nd, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"]))
    for r in rows:
        print(f"{r['capital']:>8} {r['window']:14s} {r['tier']:4s} dropped {r['dropped']:3d} CAGR {r['cagr']:7.2%} DD {r['dd']:7.2%} Calmar {r['calmar']:.2f}")
    with (OUT / "episodes.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    yr = []
    for cap in (25_000, 1_000_000):
        Y = {t: by_year(eqrun(t, cap)[0]) for t in ("B4", "B4L")}
        for y in sorted(Y["B4"]):
            yr.append(dict(capital=cap, year=y, B4=Y["B4"][y], B4L=Y["B4L"][y], diff_pp=(Y["B4L"][y] - Y["B4"][y]) * 100))
            print(cap, y, f"B4 {Y['B4'][y]:7.1%} B4L {Y['B4L'][y]:7.1%} diff {yr[-1]['diff_pp']:+.1f}pp")
    with (OUT / "episodes_by_year.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(yr[0]))
        w.writeheader()
        w.writerows(yr)


if __name__ == "__main__":
    main()
