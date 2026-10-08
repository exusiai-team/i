"""持仓尾部预算：新单定仓时，"存续旧仓 + 今天已下的新单 + 本单"在固定跌幅情景下的到期内在价值不得低于 −上限 × 权益。

情景 = (IWM 跌幅, SPY 跌幅)，相对开仓当天收盘价；内在价值不含已收权利金（偏保守），与 u03_tail_tiers 的到期损益公式同口径。
回测（portfolio_tail）与实盘（plan.plan）共用 unit_payoff / cap_units，保证同一规则。
决定与证据：.agents/notes/implemented/feature/2026-09-29-b3-book-tail-budget.md
"""
from __future__ import annotations

import math

import numpy as np
import polars as pl


def unit_payoff(legs, spot: float) -> float:
    """1 组价差在到期价 spot 的内在价值（美元，负 = 亏）；legs: [(strike, qty)]，qty 卖为负。"""
    return 100.0 * sum(q * max(k - spot, 0.0) for k, q in legs)


def shocked(spots: dict, scen) -> list[dict]:
    """spots: {"IWM": 价, "SPY": 价} → 每个情景的冲击后价格。"""
    return [{"IWM": spots["IWM"] * (1 - di), "SPY": spots["SPY"] * (1 - ds)} for di, ds in scen]


def cap_units(qty: float, pay: list[float], book: list[float], caps, equity: float) -> float:
    """把 qty 削到每个情景都满足 book + qty·pay ≥ −cap·equity 的最大整数（pay ≥ 0 的情景不约束）。"""
    for p, b, c in zip(pay, book, caps):
        if p < 0:
            qty = min(qty, math.floor((c * equity + b) / -p + 1e-9))
    return max(float(qty), 0.0)


def portfolio_tail(trades, cal, risk_frac: float, integer_notional: float, spot: dict, sym_of: dict,
                   scen=(), caps=None, max_util: float = 1.0):
    """bt.portfolio（整数张、无利息、上一日权益定仓）+ 持仓尾部预算。caps=None 时与 bt.portfolio 逐位一致。

    spot: {"IWM": {date: close}, "SPY": {...}}；sym_of: {stream: sym}；caps: 情景上限元组，或 {开仓星期几: 元组}。
    返回 (逐日权益 DataFrame[date, equity(美元), util], [(trade, units)], 被预算削减的笔数)。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(integer_notional)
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
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps     # dict 缺这一天 = 当天不设预算
        if day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                v = cap_units(u, pay, book, day_caps, eq)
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
        eq_prev = eq
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut


def book_worst(trades_done, cal, spot: dict, sym_of: dict, scen, equity_curve: dict, weekdays=None) -> list[float]:
    """已成交账本在每个有新单的交易日、开仓后的情景内在价值 / 当日定仓权益的历史最坏值（每个情景一个数）。
    weekdays：只在这些开仓星期几记录（账本仍按完整日历累积，别的日子开的仓照样在场）。"""
    by = {}
    for tr, u in trades_done:
        by.setdefault(tr.t0, []).append((tr, u))
    live, worst = [], [0.0] * len(scen)
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t in by:
            live += by[t]
            if weekdays is not None and t.weekday() not in weekdays:
                continue
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            for j, x in enumerate(sh):
                v = sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]]) for tr, u in live)
                worst[j] = min(worst[j], v / equity_curve[t])
    return worst
