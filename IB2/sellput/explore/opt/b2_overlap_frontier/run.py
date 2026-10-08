"""B2 持仓感知的新增风险约束 vs 统一缩仓前沿。

问题：已有持仓亏损 / 占用时约束新单，能否比"统一缩仓"用更少的收益换更多的回撤？
判据：统一缩仓 k∈{0.50,0.55,...,1.00}（所有流预算 ×k）在每个条件下给出 (CAGR, DD) 前沿；
规则在同一 CAGR 下的 DD 若优于前沿线性插值 → frontier_gain > 0（效率改善）。
规则集合事先固定（不调参）；每个规则只有一个事先定下的常数：减半 0.5、阈值 5%/−5%、占用 70%。

口径：沿用 b2_gate_research.gate_lib.Offline（B2、补 2023-06-14、固定日历、整数张、无利息、max_util=1），
legacy 为主，current_equity 为敏感性；$25k/$100k/$1M × slip 0.5/1.0。只写本目录。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
import gate_lib as gl  # noqa: E402

KS = tuple(round(0.5 + 0.05 * i, 2) for i in range(11))
IWM = None  # 由 main 填：B2 中 IWM 流集合


def state(opened, size_eq, peak):
    """决策时已知状态（旧仓当日损益已确认、当天退出的仓已剔除）。"""
    loss_any = loss_spy_multi = exist_spy_multi = mkt_loss_spy_multi = False
    book = 0.0
    for tr, u, k in opened:
        v = float(u * np.sum(tr.pnl[:k]))
        book += v
        s = tr.info["stream"]
        if s in SPY_MULTI:
            exist_spy_multi = True
            if v + abs(float(u * tr.pnl[0])) < 0:      # 剔除开仓摩擦后的市值浮亏
                mkt_loss_spy_multi = True
        if v < 0:
            loss_any = True
            if s in SPY_MULTI:
                loss_spy_multi = True
    return dict(book=book / size_eq, loss_any=loss_any, loss_spy_multi=loss_spy_multi, exist_spy_multi=exist_spy_multi,
                mkt_loss_spy_multi=mkt_loss_spy_multi, dd=size_eq / peak - 1)


# 规则：state, stream -> 预算倍数；("cap", x) 表示总占用上限
RULES = {
    "gate_iwm_all": lambda st, s: 0.5 if (st["loss_spy_multi"] and s in IWM) else 1.0,
    "loss_any_half_all": lambda st, s: 0.5 if st["loss_any"] else 1.0,
    "book_loss_scaled": lambda st, s: float(np.clip(1 + 10 * min(st["book"], 0.0), 0.5, 1.0)),
    "equity_dd5_half": lambda st, s: 0.5 if st["dd"] <= -0.05 else 1.0,
}
CAP_RULES = {"open_risk_cap70": 0.7}


def simulate(trades, cal, capital, mode="legacy", k=1.0, rule=None, cap=1.0):
    by_t0 = defaultdict(list)
    for tr in trades:
        by_t0[tr.t0].append(tr)
    eq = peak = float(capital)
    opened, out, n_scaled, n_orders = [], [], 0, 0
    for t in cal:
        pnl = 0.0
        keep = []
        for tr, u, kk in opened:
            while kk < len(tr.dates) and tr.dates[kk] <= t:
                pnl += u * tr.pnl[kk]
                kk += 1
            if kk < len(tr.dates):
                keep.append((tr, u, kk))
        opened = keep
        used = sum(u * tr.risk for tr, u, _ in opened)
        S = eq + pnl if mode == "current_equity" else eq
        st = state(opened, S, peak) if rule else None
        for tr in by_t0.get(t, []):
            m = rule(st, tr.info["stream"]) if rule else 1.0
            n_orders += 1
            n_scaled += m < 1.0
            u = float(np.floor(gl.RISK_FRAC * tr.info["w"] * k * m * S / tr.risk))
            room = cap * S - used
            if u * tr.risk > room:
                u = float(np.floor(room / tr.risk))
            if u <= 0:
                continue
            pnl += u * tr.pnl[0]
            used += u * tr.risk
            if len(tr.dates) > 1:
                opened.append((tr, u, 1))
        eq += pnl
        peak = max(peak, eq)
        out.append((t, eq / capital))
    return pl.DataFrame(out, schema=[("date", pl.Date), ("equity", pl.Float64)], orient="row"), n_scaled, n_orders


def frontier_dd(front, cagr):
    """统一缩仓前沿在给定 CAGR 下的 DD（线性插值；越界返回 None）。"""
    c = np.array([f["cagr"] for f in front])
    d = np.array([f["dd"] for f in front])
    o = np.argsort(c)
    if cagr < c[o][0] or cagr > c[o][-1]:
        return None
    return float(np.interp(cagr, c[o], d[o]))


def main():
    global IWM, SPY_MULTI
    off = gl.Offline()
    IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM")
    SPY_MULTI = off.spy_multi
    cal = off.calendar()
    rows, fronts = [], {}
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for mode in gl.SIZING_MODES:
            for cap in gl.CAPITALS:
                def met(eq):
                    r = off.report(eq)
                    return dict(cagr=r["cagr"], dd=r["dd"], worst_m=r["worst_m"], REP=r["REP"])
                if mode == "legacy":   # 基准必须与原引擎逐日一致
                    ref, _ = off.portfolio_reference(trades, cal, cap)
                    mine, _, _ = simulate(trades, cal, cap)
                    assert float((ref["equity"] / cap - mine["equity"]).abs().max()) < 1e-12
                front = []
                for k in KS:
                    eq, _, _ = simulate(trades, cal, cap, mode, k=k)
                    front.append(dict(k=k, **met(eq)))
                fronts[f"{cap}|{slip}|{mode}"] = front
                base = front[-1]
                cands = [(n, dict(rule=f)) for n, f in RULES.items()] + [(n, dict(cap=c)) for n, c in CAP_RULES.items()]
                for name, kw in cands:
                    eq, ns, no = simulate(trades, cal, cap, mode, **kw)
                    m = met(eq)
                    fd = frontier_dd(front, m["cagr"])
                    rows.append(dict(rule=name, capital=cap, slip=slip, sizing_mode=mode, **m,
                                     base_cagr=base["cagr"], base_dd=base["dd"],
                                     frontier_dd_at_cagr=fd,
                                     frontier_gain_pp=None if fd is None else (m["dd"] - fd) * 100,
                                     dual_vs_b2=bool(m["cagr"] > base["cagr"] and m["dd"] > base["dd"]),
                                     scaled_orders=int(ns), orders=int(no)))
    df = pl.DataFrame(rows)
    df.write_csv(HERE / "results.csv")
    (HERE / "results.json").write_text(json.dumps(dict(
        rules={**{k: "see RULES" for k in RULES}, **CAP_RULES}, uniform_ks=KS, frontiers=fronts, results=rows,
        note="frontier_gain_pp > 0：同一 CAGR 下回撤比统一缩仓浅；EOD 机制证据，REP 已被反复查看，不称 OOS"),
        indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_width_chars(200)
    print(df.filter(pl.col("sizing_mode") == "legacy").select(
        "rule", "capital", "slip", pl.col("cagr").round(4), pl.col("dd").round(4), pl.col("base_dd").round(4),
        pl.col("frontier_gain_pp").round(2), "dual_vs_b2", "scaled_orders"))
    print(df.group_by("rule").agg(pl.col("frontier_gain_pp").min().alias("min_gain"),
                                  pl.col("frontier_gain_pp").median().alias("med_gain"),
                                  (pl.col("frontier_gain_pp") > 0).sum().alias("n_pos"), pl.len()))


if __name__ == "__main__":
    main()
