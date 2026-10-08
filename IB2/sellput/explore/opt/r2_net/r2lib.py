"""R2 net tail budget: mark-aware version of tail.portfolio_tail / book_worst.

Per unit scenario value (P&L from today's equity) = intrinsic payoff at scenario + V_t,
V_t = current liability of the spread = -(mid mark) in dollars (from the g01 panel marks).
net=False reproduces tail.portfolio_tail / tail.book_worst bit-for-bit.
"""
from __future__ import annotations

import math
import sys
from bisect import bisect_right
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r1_robust"))
import lib  # noqa: E402
from lib import CAL, SPOT, S, Gates, g_lib, metrics, tail, tier_defs, _sig  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
SCEN = S.TAIL_SCEN


@lru_cache(maxsize=None)
def _trades_m(sym, wd, H, delta, width, tp, slip, gates: Gates) -> tuple:
    """Same filtering as lib._trades; each trade carries V (liability per unit, aligned to marks) in info['V'],
    plus info['p'] = (m0..., final) check data."""
    sig = _sig()
    fomc = lib.FOMC_PATCHED if gates.basis == "patched" else lib.FOMC_README
    rule = None if tp is None else g_lib.tp_rule(tp)
    out = []
    for t0, p in sorted(g_lib.panel(sym).get((wd, H, delta, width), {}).items()):
        s = sig.get(t0)
        if s is None or (s["vix"] or 99) > gates.vix_max:
            continue
        if wd == 4 and gates.ts_max is not None and not (s["ts"] is not None and s["ts"] < gates.ts_max):
            continue
        if gates.fomc and H >= 2 and any(t0 < d <= p["E"] for d in fomc):
            continue
        x = g_lib.to_trade(p, rule, slip)
        if x is not None:
            x.info = {"V": -np.asarray(p["m"], dtype=float), "slip": slip, "p": p}
            out.append(x)
    return tuple(out)


def trades_m(defs, weights, slip=0.5, gates: Gates = Gates()):
    out, sym = [], {}
    for name, w in weights.items():
        d = defs[name]
        sym[name] = d["sym"]
        for x in _trades_m(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates):
            out.append(replace(x, info={**x.info, "w": w / 0.1, "stream": name}))
    return out, sym


def _legs(tr):
    return [(l.strike, l.qty) for l in tr.legs]


def portfolio_tail_net(trades, cal, risk_frac, integer_notional, spot, sym_of, scen=(), caps=None, max_util=1.0, net=True):
    """tail.portfolio_tail with optional mark-aware (net) scenario values. net=False == tail.portfolio_tail."""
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
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if day_caps is not None and todays:
            sh = tail.shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * (tail.unit_payoff(_legs(tr), x[sym_of[tr.info["stream"]]])
                             + (tr.info["V"][k - 1] if net else 0.0))
                        for tr, u, k in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                v0 = tr.info["V"][0] if net else 0.0
                pay = [tail.unit_payoff(_legs(tr), x[s]) + v0 for x in sh]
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


def book_worst_net(trades_done, cal, spot, sym_of, scen, equity_curve, weekdays=None, net=True):
    """tail.book_worst with optional net values; positions valued with the latest mark on or before day t."""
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
            sh = tail.shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            ks = [bisect_right(tr.dates, t) for tr, _ in live]   # consumed pnl entries; mark = V[k-1]
            for j, x in enumerate(sh):
                v = sum(u * (tail.unit_payoff(_legs(tr), x[sym_of[tr.info["stream"]]]) + (tr.info["V"][k - 1] if net else 0.0))
                        for (tr, u), k in zip(live, ks))
                worst[j] = min(worst[j], v / equity_curve[t])
    return worst


def run_net(defs, weights, slip=0.5, capital=25_000, gates: Gates = Gates(), scen=SCEN, caps=None, net=True, cal=None):
    tr, sym = trades_m(defs, weights, slip, gates)
    eq, done, cut = portfolio_tail_net(tr, cal or CAL, 0.1, capital, SPOT, sym, scen, caps, net=net)
    return eq.with_columns(pl.col("equity") / capital), done, cut


def prev_equity(eq, capital):
    return dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * capital))


def round_caps(worst):
    return tuple(float(np.floor(-v * 1e4) / 1e4 + 1e-4) for v in worst)


def scale_w(w, k):
    return {n: v * k for n, v in w.items()}
