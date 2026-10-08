"""IWM 周二到期的覆盖缺口：用同一指数的 RUTW 真实盘口补上，看各档位在 README 口径下的变化。

背景：IWM 的周二到期 2024-04 才挂牌（面板里第一笔周一→周二是 2024-04-22），所以 iwm_mon1 / iwm_mon1_w4 / iwm_fri2
在 2023-06 → 2024-04 一笔都没有；A/B 的权重和 README 的回撤都没见过这段。RUTW（罗素 2000 指数周期权，现金结算）
同期每天到期，与 IWM 同一指数（配对日 ror 相关 0.96，IWM 因价差更窄每笔略高）。
这段里有样本最大的周一→周二罗素跌幅：2024-02-13（CPI，^RUT −4.07%）。

做法：A/B 的流不改任何参数，只在 IWM 该流第一笔之前的日子用 RUTW 同参数的真实成交补位（单独的流名、同一权重、
紧跟在原流之后抢额度；两者日期不重叠，所以额度顺序不变）。尾部预算情景对 RUTW 用与 IWM 相同的跌幅。
RUTW 一张合约约为 IWM 的 10 倍名义，$25k 时基本开不出整数张，只报 $100k / $1M（2 种 slip × 2 种日历 = 8 个条件）。
输出 out/gapfill.csv。
"""
from __future__ import annotations

import sys
from dataclasses import replace
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

FILL_SLOTS = {(0, 1), (4, 2)}          # 到期在周二的流：周一→周二、周五→周二
TIERS = ("A", "A5", "C", "B2", "B4", "B4L")
CONDS = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (100_000, 1_000_000)]


def portfolio_tail(trades, cal, risk_frac, notional, spot, sym_of, scen=(), caps=None, max_util=1.0):
    """tail.portfolio_tail 的多标的版：情景里 RUTW 与 IWM 同跌（逐行对照 tail.py，只把冲击的标的集合放宽）。"""
    import tail
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(notional)
    open_pos, rows, done, cut = [], [], [], 0
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if day_caps is not None and todays:
            sh = [{"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds), "RUTW": spot["RUTW"][t] * (1 - di)}
                  for di, ds in scen]
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]]) for x in sh]
                v = tail.cap_units(u, pay, book, day_caps, eq)
                cut += v < u
                u = v
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut


def first_iwm(wd, H, dl, w):
    return min(TR.panel("IWM")[(wd, H, dl, w)])


def build(tier: str, slip: float, gates, fill: bool):
    lib = TR._lib()
    w = dict(lib.S.TIERS[tier])
    out, sym = [], {}
    for n, rf in w.items():
        d = lib.stream_def(n)
        sym[n] = d["sym"]
        for x in lib._trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates):
            out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in FILL_SLOTS:
            t1 = first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            m = n + "~rutw"
            sym[m] = "RUTW"
            for x in lib._trades("RUTW", d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates):
                if x.t0 < t1:
                    out.append(replace(x, info={"w": rf / 0.1, "stream": m}))
    return out, sym


def one(args):
    tier, fill, (basis, slip, cap) = args
    lib = TR._lib()
    gates = lib.Gates(basis=basis)
    tr, sym = build(tier, slip, gates, fill)
    S = lib.S
    caps = S.TAIL_CAP.get(tier)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = portfolio_tail(tr, lib.CAL, 0.1, cap, spot, sym, S.tail_scen(tier), caps)
    eq = eq.with_columns(pl.col("equity") / cap)
    m = lib.metrics(eq)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    nfill = sum(1 for x, u in done if x.info["stream"].endswith("~rutw"))
    fill_pnl = sum(u * x.total for x, u in done if x.info["stream"].endswith("~rutw"))
    return dict(tier=tier, fill=fill, basis=basis, slip=slip, capital=cap, n=len(done), n_fill=nfill,
                fill_pnl_pct=fill_pnl / cap, worst_day=float(r.min()), worst_day_date=eq["date"][int(r.argmin()) + 1],
                cuts=int(cut), **m)


def main():
    jobs = [(t, f, c) for t in TIERS for f in (False, True) for c in CONDS]
    with Pool(6) as pool:
        rows = pool.map(one, jobs)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "gapfill.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250)
    print(df.select("tier", "fill", "basis", "slip", "capital", "n_fill", "cuts",
                    *[pl.col(c).round(3) for c in ("cagr", "dd", "calmar", "P0", "DEV", "REP", "worst_day")], "worst_day_date"))


if __name__ == "__main__":
    main()
