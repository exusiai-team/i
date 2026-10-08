"""Re-implement the B2-era 'loss -> x1.5' inverse rule on B4 (frozen: multiplier 1.5, no tuning), with and without B4 caps.
Rule: at decision time on day t, after the day's P&L of existing positions is booked and positions exiting today removed, if any open
SPY multi-day position (stream with sym SPY and h>=2; in B4 = spy_thu6) has cumulative P&L (incl. entry friction) < 0, all new orders' budget x1.5.
inv_market: loss measured excluding entry friction (as inverse.py). Also builds uniform B4 x k controls (with/without caps) for same-CAGR Calmar comparison.
Writes inverse_b4.csv, leverage_fine.csv."""
import sys, itertools
from pathlib import Path
import numpy as np, polars as pl
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b5_sizing"))
import lib as L
from tail import cap_units, shocked, unit_payoff, book_worst
import tail
env = L.Env(); S = env.S
SPY_MULTI = frozenset(n for n in S.TIERS["B4"] if S.STREAMS[n].sym == "SPY" and S.STREAMS[n].h >= 2)
print("SPY_MULTI", SPY_MULTI)
OOG = ((0.15, 0.10),)

def rule_total(open_pos):
    return 1.5 if any(tr.info["stream"] in SPY_MULTI and u * float(np.sum(tr.pnl[:k])) < 0 for tr, u, k in open_pos) else 1.0
def rule_market(open_pos):
    return 1.5 if any(tr.info["stream"] in SPY_MULTI and u * float(np.sum(tr.pnl[:k])) + abs(float(u * tr.pnl[0])) < 0 for tr, u, k in open_pos) else 1.0

def port(trades, cap, caps, mrule=None):
    """copy of tail.portfolio_tail with budget multiplier mrule(open_pos) (None = identical to tail.portfolio_tail)."""
    by = {}
    for tr in trades: by.setdefault(tr.t0, []).append(tr)
    eq = float(cap); open_pos, rows, done, cut = [], [], [], 0
    for t in env.cal:
        day, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day += u * tr.pnl[k]; k += 1
            if k < len(tr.dates): keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by.get(t, []); sh = book = None
        dc = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if dc is not None and todays:
            sh = shocked({s: env.spot[s][t] for s in ("IWM", "SPY")}, S.TAIL_SCEN)
            book = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[env.sym[tr.info["stream"]]]) for tr, u, _ in open_pos) for x in sh]
        m = mrule(open_pos) if mrule else 1.0
        for tr in todays:
            u = np.floor(L.gl.RISK_FRAC * tr.info.get("w", 1.0) * m * eq / tr.risk)
            room = eq - used
            if u * tr.risk > room: u = np.floor(room / tr.risk)
            if sh is not None:
                s = env.sym[tr.info["stream"]]
                pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                v = cap_units(u, pay, book, dc, eq); cut += v < u; u = v
            if u <= 0: continue
            if sh is not None: book = [b + u * p for b, p in zip(book, pay)]
            day += u * tr.pnl[0]; used += u * tr.risk; done.append((tr, u))
            if len(tr.dates) > 1: open_pos.append((tr, u, 1))
        eq += day; rows.append((t, eq, used / eq))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)]), done, cut

def tails(done, eqdf, cap):
    v = np.concatenate([[float(cap)], eqdf["equity"].to_numpy()[:-1]])
    prev = dict(zip(env.cal, v))
    out = {}
    for g, wd in (("fri", 4), ("mon", 0)):
        w = book_worst(done, env.cal, env.spot, env.sym, S.TAIL_SCEN, prev, weekdays={wd})
        out[g + "_excess_pp"] = max(0.0, max(-x - c for x, c in zip(w, S.TAIL_CAP["B4"][wd]))) * 100     # max over 11 scenarios of (worst loss - cap), pp of equity
        out[g + "_n_viol"] = sum(-x > c + 1e-9 for x, c in zip(w, S.TAIL_CAP["B4"][wd]))
        o = book_worst(done, env.cal, env.spot, env.sym, OOG, prev, weekdays={wd})
        out[g + "_oog"] = o[0]
    return out

rows, fine = [], []
KF = [round(0.9 + 0.05 * i, 2) for i in range(15)]      # 0.90 .. 1.60
for basis, slip, cap in itertools.product(L.BASES, (0.5, 1.0), (25_000, 100_000, 1_000_000)):
    trs = env.trades(basis, slip)
    ref_eq, _, _ = L.portfolio_tail_hook(trs, env.cal, L.gl.RISK_FRAC, cap, env.spot, env.sym, S.TAIL_SCEN, env.caps, hook=L.Legacy())
    chk, _, _ = port(trs, cap, env.caps, None)
    assert float((ref_eq["equity"] - chk["equity"]).abs().max()) < 1e-6
    for name, mr, caps in (("b4", None, env.caps), ("b4_nocaps", None, None), ("inv_total_caps", rule_total, env.caps), ("inv_total_nocaps", rule_total, None),
                           ("inv_market_caps", rule_market, env.caps), ("inv_market_nocaps", rule_market, None)):
        eq, done, cut = port(trs, cap, caps, mr)
        m = env.metrics(eq.with_columns(pl.col("equity") / cap))
        rows.append(dict(cand=name, basis=basis, slip=slip, capital=cap, cagr=m["cagr"], dd=m["dd"], REP=m["REP"], cuts=cut, **tails(done, eq, cap)))
    for k in KF:
        mult = {n: k for n in S.TIERS["B4"]}
        tk = env.trades(basis, slip, mult)
        for cm, caps in (("caps", env.caps), ("nocaps", None)):
            eq, done, cut = port(tk, cap, caps, None)
            m = env.metrics(eq.with_columns(pl.col("equity") / cap))
            fine.append(dict(mode=cm, k=k, basis=basis, slip=slip, capital=cap, cagr=m["cagr"], dd=m["dd"], **({} if k not in (1.0, 1.2) else tails(done, eq, cap))))
    print(basis, slip, cap, flush=True)
pl.DataFrame(rows).write_csv(HERE / "inverse_b4.csv"); pl.DataFrame(fine).write_csv(HERE / "leverage_fine.csv")
