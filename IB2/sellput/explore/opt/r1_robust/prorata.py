"""R1-4：尾部预算按比例分摊（替代按顺序先到先得），看结果对权重是否更不敏感。

tail.portfolio_tail 的复制，只改有上限那天的分配：先按权重与 max_util 算出当天每笔想要的张数，
再取一个共同比例 s ∈ [0,1]，使 旧仓 + s·Σ新单 在每个情景都不超上限，各笔取 floor(s·u)。无上限的日子与原函数相同。
"""
from __future__ import annotations

import math

import numpy as np
import polars as pl

from tail import shocked, unit_payoff


def portfolio_prorata(trades, cal, risk_frac, integer_notional, spot, sym_of, scen=(), caps=None, max_util=1.0):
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
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        want = []
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used - sum(v * x.risk for x, v in want)
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            want.append((tr, max(u, 0.0)))
        if day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
            new = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                       for tr, u in want) for x in sh]
            s = 1.0
            for b, n, c in zip(book, new, day_caps):
                if n < 0:
                    s = min(s, max((c * eq + b) / -n, 0.0))
            if s < 1.0:
                cut += sum(1 for _, u in want if u > 0)
                want = [(tr, math.floor(u * s + 1e-9)) for tr, u in want]
        for tr, u in want:
            if u <= 0:
                continue
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut
