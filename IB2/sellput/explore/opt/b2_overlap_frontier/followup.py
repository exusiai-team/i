"""跟进 run.py 的两个发现。

A. 条件收益诊断：新单开仓时若有亏损中的旧仓（SPY 多日 / 任意），这笔新单的每单位风险收益是否更高？
   逐笔按 trade.total/risk（每组，与定仓无关），按流分组比较；只用开仓时已知状态分组。
B. 占用上限 × 放大：cap∈{0.6,0.7,0.8,0.9} × k∈{1.0,...,1.5}，每组在 12 个条件（3 资金×2 slip×2 定仓）
   对照同口径 B2；只有 12/12 同时 CAGR 更高且 DD 更浅才算双优。这是显式网格，结果标为探索性、样本内。
"""
from __future__ import annotations

import json
from collections import defaultdict

import numpy as np
import polars as pl

import run as R
from run import gl

CAPS = (0.6, 0.7, 0.8, 0.9)
KUP = (1.0, 1.1, 1.2, 1.3, 1.4, 1.5)


def conditional(off, trades, cal, capital=100_000):
    """重放 B2 legacy，记录每笔新单开仓时的旧仓状态与该笔的每组收益/风险。"""
    by_t0 = defaultdict(list)
    for tr in trades:
        by_t0[tr.t0].append(tr)
    eq, opened, recs = float(capital), [], []
    for t in cal:
        pnl, keep = 0.0, []
        for tr, u, k in opened:
            while k < len(tr.dates) and tr.dates[k] <= t:
                pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        opened = keep
        used = sum(u * tr.risk for tr, u, _ in opened)
        st = R.state(opened, eq, eq)
        for tr in by_t0.get(t, []):
            u = float(np.floor(0.1 * tr.info["w"] * eq / tr.risk))
            if u * tr.risk > eq - used:
                u = float(np.floor((eq - used) / tr.risk))
            recs.append(dict(stream=tr.info["stream"], t0=t, ret=float(np.sum(tr.pnl)) / tr.risk,
                             loss_spy_multi=st["loss_spy_multi"], loss_any=st["loss_any"], util=used / eq))
            if u <= 0:
                continue
            pnl += u * tr.pnl[0]
            used += u * tr.risk
            if len(tr.dates) > 1:
                opened.append((tr, u, 1))
        eq += pnl
    return pl.DataFrame(recs)


def main():
    off = gl.Offline()
    R.IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM")
    R.SPY_MULTI = off.spy_multi
    cal = off.calendar()
    out = {}
    # A
    d = conditional(off, off.flatten(off.load_streams(0.5)), cal)
    tabs = {}
    for flag in ("loss_spy_multi", "loss_any"):
        g = d.group_by(flag).agg(pl.len().alias("n"), pl.col("ret").mean().alias("mean"),
                                 pl.col("ret").median().alias("median"), (pl.col("ret") < 0).mean().alias("p_loss"),
                                 pl.col("ret").min().alias("worst")).sort(flag)
        tabs[flag] = g.to_dicts()
        print(flag); print(g)
    gs = d.group_by("stream", "loss_any").agg(pl.len().alias("n"), pl.col("ret").mean().alias("mean")).sort("stream", "loss_any")
    print(gs)
    d = d.with_columns(pl.col("util").cut([0.5, 0.7, 0.85], labels=["<50%", "50-70%", "70-85%", ">=85%"]).alias("util_bin"))
    gu = d.group_by("util_bin").agg(pl.len().alias("n"), pl.col("ret").mean().alias("mean"),
                                    (pl.col("ret") < 0).mean().alias("p_loss"), pl.col("ret").min().alias("worst")).sort("util_bin")
    print(gu)
    out["conditional"] = dict(by_flag=tabs, by_stream=gs.to_dicts(), by_util=gu.to_dicts(),
                              note="ret = 每组总 P&L / 每组最大风险（含费用、slip 0.5），与张数无关；$100k legacy 的开仓时状态")
    # B
    rows = []
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for mode in gl.SIZING_MODES:
            for capital in gl.CAPITALS:
                base = off.report(R.simulate(trades, cal, capital, mode)[0])
                for cap in CAPS:
                    for k in KUP:
                        r = off.report(R.simulate(trades, cal, capital, mode, k=k, cap=cap)[0])
                        rows.append(dict(cap=cap, k=k, capital=capital, slip=slip, sizing_mode=mode,
                                         cagr=r["cagr"], dd=r["dd"], REP=r["REP"], base_cagr=base["cagr"], base_dd=base["dd"],
                                         dual=bool(r["cagr"] > base["cagr"] and r["dd"] > base["dd"])))
    g = pl.DataFrame(rows)
    g.write_csv(R.HERE / "cap_grid.csv")
    s = (g.group_by("cap", "k").agg(pl.col("dual").sum().alias("n_dual"), pl.len().alias("n"),
                                    ((pl.col("cagr") - pl.col("base_cagr")) * 100).min().alias("min_dcagr_pp"),
                                    ((pl.col("dd") - pl.col("base_dd")) * 100).min().alias("min_ddd_pp"))
         .sort("cap", "k"))
    pl.Config.set_tbl_rows(40)
    print(s)
    out["cap_grid_summary"] = s.to_dicts()
    (R.HERE / "followup.json").write_text(json.dumps(out, indent=1, default=str, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
