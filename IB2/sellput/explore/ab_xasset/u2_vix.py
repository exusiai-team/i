"""U 口径重测 试错表"SPX 30 天价差 … VIX 期权"一行里的 VIX 卖 call 价差（opt/s04_vix.py、s05_slip.py 的 3 个入围结构）。

原结论：VIX 卖 call 价差与 SPX put 价差日相关 0.0–0.2，组合 Sharpe 0.85 → 1.1–1.3；但按对手价（slip 1.0）成交时单独 Sharpe 只剩约 0.1，
优势等于买卖价差，否掉。
U 对 VIX 腿本身不改什么：VIX 期权在到期前 ≤ 2 个日历日按真实盘口平掉（不进到期结算，所以没有到期买回成本），FOMC 门槛不适用。
U 改的是账户层：$25k / $100k / $1M、整数张、上一日权益定仓、slip {0.5, 1.0}，以及对照换成 U 下的 C80G / B4G / B4XG。
所以这里做两件事：
  1) 逐笔（每 1 美元风险的日 P&L，opt/strat.metrics）：slip 0 / 0.5 / 1.0，IS（≤ 2025-06-30）/ OOS / 全段，与原 s05 同口径，数据延到现在。
  2) 账户：单独账户（rf 0.1 / 0.3）与加进 C80G / B4G / B4XG（rf 0.05 / 0.10 / 0.20，排最后抢额度），6 个条件，对同档基线数双优。
     VIX 腿不进尾部账本（情景是 IWM / SPY 跌幅，卖 VIX call 价差在跌时亏，不计入等于对它最宽松），只占额度。
输出 out/u2_vix_trade.csv、out/u2_vix_acct.csv。用法：python -B u2_vix.py
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import polars as pl

import common as C
import u2_i2_lib as X

VIX_CFG = {"vix_c45_d30_w50_tp75": ((45, 39, 52), "call", 0.3, 0.5, {"tp": 0.75, "exit_dte": 2}),
           "vix_c60_d40_w50_tp75": ((60, 53, 75), "call", 0.4, 0.5, {"tp": 0.75, "exit_dte": 2}),
           "vix_c90_d30_w10_tp50": ((90, 76, 110), "call", 0.3, 0.1, {"tp": 0.5, "exit_dte": 2})}


_BOOK = None


def vix_trades(slip):
    global _BOOK
    from s04_vix import vix_book
    from strat import build
    if _BOOK is None:
        _BOOK = vix_book()
    b = _BOOK
    b.slip = slip
    out = {}
    for name, ((dte, lo, hi), side, delta, width, rule) in VIX_CFG.items():
        spec = {"dte": dte, "lo": lo, "hi": hi, side: (delta, width)}
        ts = []
        for t in b.dates:
            legs = build(b, t, spec)
            tr = b.open(t, legs) if legs else None
            if tr is None or tr.cost0 >= 0:
                continue
            P = b.path(tr)
            if len(P["dates"]) >= 1:
                x = b.realize(tr, P, **rule)
                if x.exit != "open":
                    ts.append(x)
        out[name] = ts
    return out, b.dates


def per_trade():
    from strat import IS_END, OOS_START, daily_pnl, metrics
    rows, cache = [], {}
    for slip in (0.0, 0.5, 1.0):
        T, cal = vix_trades(slip)
        cache[slip] = T
        for name, ts in T.items():
            pnl, risk = daily_pnl(ts, cal)
            r = dict(name=name, slip=slip, n=len(ts), first=str(ts[0].t0), last=str(ts[-1].t0),
                     ror=float(np.mean([x.total / x.risk for x in ts])), worst=float(min(x.total / x.risk for x in ts)))
            for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
                m = metrics(pnl, risk, cal, a, z)
                r.update({f"{tag}_ann": m.get("ann"), f"{tag}_sharpe": m.get("sharpe"), f"{tag}_mdd": m.get("mdd")})
            rows.append(r)
            print(r, flush=True)
    pl.DataFrame(rows).write_csv(C.OUT / "u2_vix_trade.csv")
    return cache


def tag(ts, name, rf):
    return [replace(x, info={"w": rf / 0.1, "stream": name, "nobook": True}) for x in ts]


def acct(cache):
    rows = []
    cal = X.lib().CAL
    for (slip, cap) in X.CONDS:
        T = cache[slip]
        for name, ts in T.items():
            for rf in (0.1, 0.3):
                eq, done = X.port(tag(ts, name, rf), {name: "VIX"}, (), None, cap)
                rows.append(dict(kind="solo", name=name, rf=rf, slip=slip, capital=cap, n=len(done), **X.metrics(eq)))
        for tier in ("C80G", "B4G", "B4XG"):
            w, sc, cp = X.tier(tier)
            base, sym = X.build(w, slip)
            eq, done = X.port(base, sym, sc, cp, cap)
            rows.append(dict(kind=tier, name="base", rf=0.0, slip=slip, capital=cap, n=len(done), **X.metrics(eq)))
            for name, ts in T.items():
                for rf in (0.05, 0.10, 0.20):
                    extra = [x for x in tag(ts, name, rf) if x.t0 >= cal[0] and x.dates[-1] <= cal[-1]]
                    eq, done = X.port(base + extra, {**sym, name: "VIX"}, sc, cp, cap)
                    rows.append(dict(kind=tier, name=name, rf=rf, slip=slip, capital=cap, n=len(done), **X.metrics(eq)))
        print(slip, cap, "done", flush=True)
    d = pl.DataFrame(rows)
    d.write_csv(C.OUT / "u2_vix_acct.csv")
    out = []
    for tier in ("C80G", "B4G", "B4XG"):
        b = d.filter((pl.col("kind") == tier) & (pl.col("name") == "base")).sort("slip", "capital")
        for (name, rf), g in d.filter((pl.col("kind") == tier) & (pl.col("name") != "base")).group_by("name", "rf"):
            g = g.sort("slip", "capital")
            dual = int(((g["cagr"] > b["cagr"]) & (g["dd"] >= b["dd"] - 1e-12)).sum())
            m = g.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
            mb = b.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
            out.append(dict(tier=tier, name=name, rf=rf, dual=dual, cagr=m["cagr"], dd=m["dd"], cagr_b=mb["cagr"], dd_b=mb["dd"],
                            d_cal_med=float((g["calmar"] - b["calmar"]).median())))
    s = pl.DataFrame(out).sort("tier", "name", "rf")
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_width_chars(220)
    print(s)
    print(d.filter(pl.col("kind") == "solo").select("name", "rf", "slip", "capital", "n", "cagr", "dd", "calmar"))


def main():
    acct(per_trade())


if __name__ == "__main__":
    main()
