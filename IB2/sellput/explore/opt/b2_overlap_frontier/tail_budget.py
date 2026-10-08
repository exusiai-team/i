"""已有持仓 + 新单的尾部情景预算。

每个开仓决策：存续旧仓 + 当日已开新单 + 本单 u 张，在 SCEN 的每个 (IWM 跌幅, SPY 跌幅) 下的到期内在价值
（不含已收权利金，偏保守）不得低于 −cap_s × 定仓权益；超过就把 u 削到满足为止（整数）。
cap_s 不调参：取 B2（无规则、$100k、slip 0.5、legacy）在该情景下的历史最坏值（tail_check 同口径），
即"尾部不比 B2 历史最坏更差"。四个配置：
  b2_tailcap      B2 + 尾部预算
  inv_tailcap     亏损时 ×1.5 + 尾部预算
  uni114_tailcap  统一 ×1.14（≈ inv 同 CAGR 杠杆）+ 尾部预算（对照：信号 vs 杠杆）
  inv             亏损时 ×1.5（无预算，参照）
12 条件；报告 CAGR/DD、对 B2 双优、统一缩放前沿收益，以及 $100k .5 下五个情景的历史最坏值。
"""
from __future__ import annotations

import json
from collections import defaultdict

import numpy as np
import polars as pl

import run as R
from run import gl

SCEN = ((0.02, 0.01), (0.02, 0.02), (0.04, 0.02), (0.01, 0.03), (0.06, 0.04))
INV = lambda st, s: 1.5 if st["loss_spy_multi"] else 1.0  # noqa: E731


def unit_pay(tr, sym, S):
    return 100 * sum(l.qty * max(l.strike - S, 0.0) for l in tr.legs)


def sim(trades, cal, capital, spot, sym, mode="legacy", k=1.0, rule=None, caps=None, track=False):
    by_t0 = defaultdict(list)
    for tr in trades:
        by_t0[tr.t0].append(tr)
    eq = peak = float(capital)
    opened, out, worst, cut = [], [], [0.0] * len(SCEN), 0
    for t in cal:
        pnl, keep = 0.0, []
        for tr, u, kk in opened:
            while kk < len(tr.dates) and tr.dates[kk] <= t:
                pnl += u * tr.pnl[kk]
                kk += 1
            if kk < len(tr.dates):
                keep.append((tr, u, kk))
        opened = keep
        used = sum(u * tr.risk for tr, u, _ in opened)
        E = eq + pnl if mode == "current_equity" else eq
        st = R.state(opened, E, peak) if rule else None
        todays = by_t0.get(t, [])
        shocked = None
        if (caps is not None or track) and todays:
            shocked = [{s: spot[s][t] * (1 - (di if s == "IWM" else ds)) for s in ("IWM", "SPY")} for di, ds in SCEN]
            book = [sum(u * unit_pay(tr, sym[tr.info["stream"]], sh[sym[tr.info["stream"]]]) for tr, u, _ in opened)
                    for sh in shocked]
        for tr in todays:
            m = rule(st, tr.info["stream"]) if rule else 1.0
            u = float(np.floor(0.1 * tr.info["w"] * k * m * E / tr.risk))
            if u * tr.risk > E - used:
                u = float(np.floor((E - used) / tr.risk))
            if shocked is not None:
                s = sym[tr.info["stream"]]
                pay = [unit_pay(tr, s, sh[s]) for sh in shocked]
                if caps is not None:
                    for j, p in enumerate(pay):
                        if p < 0:
                            lim = float(np.floor((caps[j] * E + book[j]) / -p + 1e-9))
                            if lim < u:
                                u, cut = max(lim, 0.0), cut + 1
            if u <= 0:
                continue
            if shocked is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            pnl += u * tr.pnl[0]
            used += u * tr.risk
            if len(tr.dates) > 1:
                opened.append((tr, u, 1))
        if shocked is not None:
            worst = [min(w, b / E) for w, b in zip(worst, book)]
        eq += pnl
        peak = max(peak, eq)
        out.append((t, eq / capital))
    return pl.DataFrame(out, schema=[("date", pl.Date), ("equity", pl.Float64)], orient="row"), worst, cut


def main():
    off = gl.Offline()
    R.IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM")
    R.SPY_MULTI = off.spy_multi
    sym = {n: off.streams[n].sym for n in off.tier}
    cal = off.calendar()
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    t05 = off.flatten(off.load_streams(0.5))
    _, b2w, _ = sim(t05, cal, 100_000, spot, sym, track=True)
    caps = [-w for w in b2w]
    print("caps (B2 $100k .5 historical worst):", [round(c, 4) for c in caps])
    cfgs = {"b2_tailcap": dict(caps=caps), "inv_tailcap": dict(rule=INV, caps=caps),
            "uni114_tailcap": dict(k=1.14, caps=caps), "inv": dict(rule=INV)}
    rows = []
    KS = tuple(round(0.5 + 0.05 * i, 2) for i in range(21))
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for mode in gl.SIZING_MODES:
            for capital in gl.CAPITALS:
                front = []
                for k in KS:
                    r = off.report(R.simulate(trades, cal, capital, mode, k=k)[0])
                    front.append(dict(k=k, cagr=r["cagr"], dd=r["dd"]))
                base = next(f for f in front if f["k"] == 1.0)
                for name, kw in cfgs.items():
                    eq, w, cut = sim(trades, cal, capital, spot, sym, mode, track=True, **kw)
                    r = off.report(eq)
                    fd = R.frontier_dd(front, r["cagr"])
                    rows.append(dict(cfg=name, capital=capital, slip=slip, sizing_mode=mode, cagr=r["cagr"], dd=r["dd"],
                                     REP=r["REP"], IS=r["IS"], base_cagr=base["cagr"], base_dd=base["dd"],
                                     frontier_gain_pp=None if fd is None else (r["dd"] - fd) * 100,
                                     dual_vs_b2=bool(r["cagr"] > base["cagr"] and r["dd"] > base["dd"]),
                                     tail_ok=bool(all(x >= -c - 1e-9 for x, c in zip(w, caps))),
                                     worst_i4s2=w[2], worst_i6s4=w[4], cuts=cut))
    df = pl.DataFrame(rows)
    df.write_csv(R.HERE / "tail_budget.csv")
    pl.Config.set_tbl_width_chars(260)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(20)
    print(df.filter(pl.col("sizing_mode") == "legacy").select(
        "cfg", "capital", "slip", (pl.col("cagr") * 100).round(1), (pl.col("dd") * 100).round(2),
        (pl.col("base_cagr") * 100).round(1), (pl.col("base_dd") * 100).round(2), pl.col("frontier_gain_pp").round(2),
        "dual_vs_b2", "tail_ok", (pl.col("worst_i4s2") * 100).round(1), (pl.col("worst_i6s4") * 100).round(1), "cuts"))
    print(df.group_by("cfg").agg(pl.col("dual_vs_b2").sum().alias("n_dual"), pl.col("tail_ok").sum().alias("n_tail_ok"),
                                 (pl.col("dual_vs_b2") & pl.col("tail_ok")).sum().alias("n_dual_tail"),
                                 pl.col("frontier_gain_pp").median().alias("med_gain"),
                                 ((pl.col("cagr") - pl.col("base_cagr")) * 100).min().alias("min_dcagr"),
                                 ((pl.col("dd") - pl.col("base_dd")) * 100).min().alias("min_ddd"), pl.len()).sort("cfg"))
    (R.HERE / "tail_budget.json").write_text(json.dumps(dict(scen=SCEN, caps=caps, results=rows),
                                                        indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
