"""反向诊断（事先固定，不调参）：旧 SPY 多日仓亏损时新单预算 ×1.5。带三组对照拆开机制：
  inv_loss_total   累计浮亏（含开仓摩擦）< 0 → ×1.5（主规则）
  inv_loss_market  剔除开仓摩擦后仍浮亏 → ×1.5（排除"周四开仓费用让周五必然触发"的退化）
  inv_exist        只要有 SPY 多日仓存续就 ×1.5（不看盈亏；= 日历/重叠效应）
  inv_profit       SPY 多日仓存续且无一亏损 → ×1.5（盈利条件对照）
对照统一放大/缩小前沿 k∈{0.50,...,1.50}：同一 CAGR 下 DD 是否更浅（frontier_gain_pp）。只作机制诊断。
"""
from __future__ import annotations

import json

import numpy as np
import polars as pl

import run as R
from run import gl

KS = tuple(round(0.5 + 0.05 * i, 2) for i in range(21))
RULES = {
    "inv_loss_total": lambda st, s: 1.5 if st["loss_spy_multi"] else 1.0,
    "inv_loss_market": lambda st, s: 1.5 if st["mkt_loss_spy_multi"] else 1.0,
    "inv_exist": lambda st, s: 1.5 if st["exist_spy_multi"] else 1.0,
    "inv_profit": lambda st, s: 1.5 if (st["exist_spy_multi"] and not st["loss_spy_multi"]) else 1.0,
}


def main():
    off = gl.Offline()
    R.IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM")
    R.SPY_MULTI = off.spy_multi
    cal = off.calendar()
    rows = []
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for mode in gl.SIZING_MODES:
            for cap in gl.CAPITALS:
                front = []
                for k in KS:
                    eq = R.simulate(trades, cal, cap, mode, k=k)[0]
                    r = off.report(eq)
                    v = eq["equity"].to_numpy()
                    front.append(dict(k=k, cagr=r["cagr"], dd=r["dd"], worst_day=float((v[1:] / v[:-1] - 1).min())))
                base = next(f for f in front if f["k"] == 1.0)
                for name, rule in RULES.items():
                    eq, _, _ = R.simulate(trades, cal, cap, mode, rule=rule)
                    r = off.report(eq)
                    v = eq["equity"].to_numpy()
                    fd = R.frontier_dd(front, r["cagr"])
                    n_up = sum(1 for _ in [])  # 占位：逐单计数见 counts
                    rows.append(dict(rule=name, capital=cap, slip=slip, sizing_mode=mode, cagr=r["cagr"], dd=r["dd"],
                                     base_cagr=base["cagr"], base_dd=base["dd"], base_worst_day=base["worst_day"],
                                     frontier_dd=fd, frontier_gain_pp=None if fd is None else (r["dd"] - fd) * 100,
                                     worst_day=float((v[1:] / v[:-1] - 1).min()), worst_m=r["worst_m"], REP=r["REP"],
                                     dual_vs_b2=bool(r["cagr"] > base["cagr"] and r["dd"] > base["dd"])))
    df = pl.DataFrame(rows)
    df.write_csv(R.HERE / "inverse.csv")
    pl.Config.set_tbl_width_chars(250)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(20)
    print(df.filter((pl.col("sizing_mode") == "legacy")).select(
        "rule", "capital", "slip", (pl.col("cagr") * 100).round(1), (pl.col("dd") * 100).round(2),
        (pl.col("base_cagr") * 100).round(1), (pl.col("base_dd") * 100).round(2), pl.col("frontier_gain_pp").round(2),
        (pl.col("worst_day") * 100).round(2), (pl.col("base_worst_day") * 100).round(2), "dual_vs_b2"))
    print(df.group_by("rule").agg((pl.col("frontier_gain_pp") > 0).sum().alias("n_frontier_pos"),
                                  pl.col("frontier_gain_pp").min().alias("min_gain"),
                                  pl.col("frontier_gain_pp").median().alias("med_gain"),
                                  pl.col("dual_vs_b2").sum().alias("n_dual"), pl.len()).sort("rule"))
    (R.HERE / "inverse.json").write_text(json.dumps(dict(rules=list(RULES), uniform_ks=KS, results=rows),
                                                    indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
