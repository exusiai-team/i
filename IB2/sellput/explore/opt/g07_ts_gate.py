"""G07：VIX 期限结构门槛（ts = VIX / VIX3M，开仓当天收盘）。

(1) 长历史（^RUT，2006-07 起，VIX ≤ 30）：各阈值下被挡掉的比例、挡掉的与留下的尾部频率。
(2) 组合（g01 面板重放，$25k 整数张，slip 0.5）：A / B 的 IWM 流在 ts ≥ 阈值时不开 / 减半，
    IS（P0 + DEV）选阈值，REP 样本外。
"""
from __future__ import annotations

import polars as pl

from final import _sig
from g06_gates import ev
from g_lib import TIERS, fmt, report, tier

print("== 长历史：ts 阈值（VIX ≤ 30，2006-07 起）")
e = ev.filter(pl.col("ts").is_not_null())
for leg in ("周末", "周一→周二"):
    x = e.filter(pl.col("leg") == leg)
    for th in (0.90, 0.95, 0.97, 1.0, 1.03):
        a, b = x.filter(pl.col("ts") >= th), x.filter(pl.col("ts") < th)
        print(f"  {leg} ts≥{th:.2f}: 挡掉 {a.height / x.height:5.1%}（{a.height}）| 挡掉的 P≤−2% {(a['fwd'] <= -0.02).mean():.3f} "
              f"P≤−3% {(a['fwd'] <= -0.03).mean():.3f} P(z≤−2) {(a['z'] <= -2).mean():.3f} | 留下的 P≤−3% {(b['fwd'] <= -0.03).mean():.4f} "
              f"P(z≤−2) {(b['z'] <= -2).mean():.4f} 最差 {b['fwd'].min():.3f}")


def ts_of(t0):
    return _sig()[t0]["ts"]


IWM1 = ("iwm_fri1", "iwm_mon1", "iwm_mon2")
print("\n== 组合：IWM 流在 ts ≥ 阈值时不开")
for name in ("A", "B"):
    print(f"-- {name}")
    print(f"   原档          {fmt(report(tier(name)[0]))}")
    for th in (0.95, 0.97, 1.0, 1.03):
        for which in ("fri", "all"):
            names = ("iwm_fri1",) if which == "fri" else IWM1
            ent = {n: (lambda th: lambda t0, p: ts_of(t0) < th)(th) for n in names}
            eq, _ = tier(name, entry=ent)
            print(f"   ts<{th:.2f} {which:3s}  {fmt(report(eq))}")
