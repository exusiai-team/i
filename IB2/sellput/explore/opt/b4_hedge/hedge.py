"""Friday deep-OTM protective put hedge stream + B3 tail-budget engine variant (real quotes only)."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path.insert(0, str(OPT / "b3")); sys.path.insert(0, str(OPT)); sys.path.insert(0, str(OPT / "b2_gate_research"))
import select_k as SK  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402
from bt import Leg, Trade  # noqa: E402

FEE = 0.65
OOG = ((0.15, 0.10),)          # out-of-grid scenario (IWM -15%, SPY -10%)
_Q = {}


def quotes(sym):
    if sym not in _Q:
        q = pl.read_parquet(OPT / "_enriched" / f"{sym}_dte50.parquet",
                            columns=["date", "expiration", "strike", "right", "bid", "ask", "mid", "F"])
        _Q[sym] = q.filter(pl.col("right") == "P")
    return _Q[sym]


def build_hedges(env, basis, slip, sym, m, stats=None):
    """{Friday: Trade} per-contract hedge trades; one per Friday having an iwm_fri1_w4 trade."""
    trs = env.trades(basis, slip)
    fri = {}
    for x in trs:
        if x.t0.weekday() == 4 and x.info["stream"] == "iwm_fri1_w4":
            fri[x.t0] = x.legs[0].exp
    q = quotes(sym)
    settle = env.spot[sym]                       # yfinance close (same as books.settle_prices)
    out, st = {}, dict(days=len(fri), noquote=0, zero=0, nosettle=0)
    for t, E in sorted(fri.items()):
        d = q.filter((pl.col("date") == t) & (pl.col("expiration") == E))
        if d.is_empty():
            st["noquote"] += 1; continue
        F = float(d["F"][0]); tgt = F * (1 - m)
        s = d["strike"].to_numpy(); i = int(np.argmin(np.abs(s - tgt))); r = d.row(i, named=True)
        if r["bid"] == 0 and r["ask"] == 0:
            st["zero"] += 1; continue
        S_ = settle.get(E)
        if S_ is None:
            st["nosettle"] += 1; continue
        entry = r["mid"] + slip * (r["ask"] - r["bid"]) / 2
        intr = max(r["strike"] - S_, 0.0)
        p0 = (r["mid"] - entry) * 100 - FEE
        p1 = (intr - r["mid"]) * 100 - (FEE if intr > 0 else 0.0)
        tr = Trade(t, [Leg(E, "P", float(r["strike"]), 1)], entry * 100, entry * 100 + FEE, [t, E],
                   np.array([p0, p1]), "expiry", {"stream": f"hedge_{sym}", "w": 1.0, "hedge": True,
                                                   "entry": entry, "delta_m": r["strike"] / F - 1})
        out[t] = tr
    if stats is not None:
        st["used"] = len(out); stats.update(st)
    return out


def portfolio_h(trades, cal, risk_frac, notional, spot, sym_of, scen, caps, hedges=None, p=0.0, max_util=1.0):
    """tail.portfolio_tail + hedge trades (sized by premium budget p*equity) placed first each day."""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    hedges = hedges or {}
    eq = float(notional); open_pos, rows, done, cut = [], [], [], 0
    hsp = 0.0                              # hedge premium spent (entry cost, incl fees)
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]; k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = list(by_t0.get(t, []))
        if t in hedges and todays:
            todays = [hedges[t]] + todays
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if day_caps is not None and todays:
            sh = tail.shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            if tr.info.get("hedge"):
                u = float(np.floor(p * eq / tr.risk))
                room = max_util * eq - used
                if u * tr.risk > room:
                    u = float(np.floor(room / tr.risk))
                if u <= 0:
                    continue
                if sh is not None:
                    s = sym_of[tr.info["stream"]]
                    pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                    book = [b + u * pp for b, pp in zip(book, pay)]
                hsp += u * tr.risk
                day_pnl += u * tr.pnl[0]; used += u * tr.risk
                done.append((tr, u)); open_pos.append((tr, u, 1))
                continue
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                v = tail.cap_units(u, pay, book, day_caps, eq)
                cut += v < u
                u = v
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * pp for b, pp in zip(book, pay)]
            day_pnl += u * tr.pnl[0]; used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut, hsp


class HEnv(SK.Env):
    def __init__(self):
        super().__init__()
        self.sym2 = {**self.sym, "hedge_IWM": "IWM", "hedge_SPY": "SPY"}
        self._h = {}

    def hedges(self, basis, slip, sym, m, stats=None):
        key = (basis, slip, sym, m)
        if key not in self._h:
            st = {}
            self._h[key] = (build_hedges(self, basis, slip, sym, m, st), st)
        return self._h[key][0] if stats is None else (stats.update(self._h[key][1]) or self._h[key][0])

    def runh(self, basis, slip, capital, k, hsym=None, m=None, p=0.0, scen=SK.TAIL_SCEN, caps=S.TAIL_CAP["B3"]):
        h = self.hedges(basis, slip, hsym, m) if hsym else None
        eq, done, cut, hsp = portfolio_h(self.trades(basis, slip, k), self.cal, 0.1, capital, self.spot, self.sym2,
                                         scen, caps, h, p)
        return eq.with_columns(pl.col("equity") / capital), done, cut, hsp
