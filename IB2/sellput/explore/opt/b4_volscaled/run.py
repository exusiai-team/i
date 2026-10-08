"""B4 vol-scaled tail scenarios vs B3. Frozen choices (set BEFORE looking at results):
 sigma = sigma.py (ATM IV ~30d expiry, known at entry-day close); 1-day horizon: shock = z * sigma * sqrt(1/252).
 Z scenarios (z_IWM, z_SPY): sync z in {1.5,2,3,4,5,6,8}; non-sync (1.5,1),(3,2),(4.5,3),(1,3.5).
 caps = B2 worst in-book value per (Mon/Fri, scenario) over 12 conditions, rounded UP to 1bp. k in 1.00..1.40 step .02.
 Best-k rule: max n_dual over k (tie -> max min dDD)."""
import sys, json, math
from pathlib import Path
import numpy as np, polars as pl
HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path.insert(0, str(OPT / "b3")); sys.path.insert(0, str(HERE)); sys.path.insert(0, str(OPT))
import select_k as SK
import tail, strategy, bt
import gate_lib as gl
from sigma import sigma

ZSCEN = tuple((z, z) for z in (1.5, 2, 3, 4, 5, 6, 8)) + ((1.5, 1.0), (3.0, 2.0), (4.5, 3.0), (1.0, 3.5))
KS = tuple(round(1.0 + 0.02 * i, 2) for i in range(21))
SIG = {s: sigma(s)[0] for s in ("IWM", "SPY")}
H = math.sqrt(1 / 252)


def shocks(t, spot, scen_z):
    si, ss = SIG["IWM"][t], SIG["SPY"][t]
    return [{"IWM": spot["IWM"][t] * (1 - zi * si * H), "SPY": spot["SPY"][t] * (1 - zs * ss * H)} for zi, zs in scen_z]


def legs(tr):
    return [(l.strike, l.qty) for l in tr.legs]


def portfolio_vs(trades, cal, risk_frac, notional, spot, sym_of, caps=None, max_util=1.0):
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(notional)
    open_pos = []
    rows = []
    done = []
    cut = 0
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
        dc = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if dc is not None and todays:
            sh = shocks(t, spot, ZSCEN)
            book = [sum(u * tail.unit_payoff(legs(tr), x[sym_of[tr.info["stream"]]]) for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pay = [tail.unit_payoff(legs(tr), x[s]) for x in sh]
                v = tail.cap_units(u, pay, book, dc, eq)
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


def book_worst_vs(done, cal, spot, sym_of, eqc, weekdays):
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    live, worst = [], [0.0] * len(ZSCEN)
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t in by:
            live += by[t]
            if t.weekday() not in weekdays:
                continue
            for j, x in enumerate(shocks(t, spot, ZSCEN)):
                v = sum(u * tail.unit_payoff(legs(tr), x[sym_of[tr.info["stream"]]]) for tr, u in live)
                worst[j] = min(worst[j], v / eqc[t])
    return worst


def prev_eq(env, eq, cap):
    return dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))


def run_v(env, basis, slip, cap, k, caps):
    eq, done, cut = portfolio_vs(env.trades(basis, slip, k), env.cal, gl.RISK_FRAC, cap, env.spot, env.sym, caps)
    return eq.with_columns(pl.col("equity") / cap), done, cut


def main():
    env = SK.Env()
    assert all(t in SIG["IWM"] and t in SIG["SPY"] for t in env.cal), "missing sigma on calendar day"
    conds = [(b, s, c) for b in SK.BASES for s in gl.SLIPS for c in gl.CAPITALS]
    md = 0.0
    for b, s, c in conds:
        ref, _ = bt.portfolio(env.trades(b, s), env.cal, gl.RISK_FRAC, max_util=1.0, cash_rate=None, integer_notional=c)
        mine, _, _ = portfolio_vs(env.trades(b, s), env.cal, gl.RISK_FRAC, c, env.spot, env.sym, None)
        md = max(md, float(np.max(np.abs(ref["equity"].to_numpy() - mine["equity"].to_numpy()))))
    print("EQUIV max abs diff vs bt.portfolio (B2, 12 cond):", md)
    assert md == 0.0
    worst = {0: [0.0] * len(ZSCEN), 4: [0.0] * len(ZSCEN)}
    for b, s, c in conds:
        eq, done, _ = run_v(env, b, s, c, 1.0, None)
        pe = prev_eq(env, eq, c)
        for wd in worst:
            worst[wd] = [min(a, x) for a, x in zip(worst[wd], book_worst_vs(done, env.cal, env.spot, env.sym, pe, {wd}))]
    caps = {wd: tuple(float(np.floor(-x * 1e4) / 1e4 + 1e-4) for x in w) for wd, w in worst.items()}
    print("VOL CAPS", caps)
    for b, s, c in conds:
        assert run_v(env, b, s, c, 1.0, caps)[2] == 0, "B2 cut"
    B3C = strategy.TAIL_CAP["B3"]
    base = {}
    for b, s, c in conds:
        eq, done, cut = env.run(b, s, c, 1.14, B3C)
        base[(b, s, c)] = (env.metrics(eq), cut)
    rows = []
    for k in KS:
        for b, s, c in conds:
            eq, done, cut = run_v(env, b, s, c, k, caps)
            m = env.metrics(eq)
            pe = prev_eq(env, eq, c)
            viol = 0
            for wd in (0, 4):
                w = tail.book_worst(done, env.cal, env.spot, env.sym, strategy.TAIL_SCEN, pe, weekdays={wd})
                viol += sum(x < -cp - 1e-9 for x, cp in zip(w, B3C[wd]))
            bm = base[(b, s, c)][0]
            rows.append(dict(k=k, basis=b, slip=s, capital=c, cagr=m["cagr"], dd=m["dd"], REP=m["REP"], cuts=cut, viol=viol,
                             b3_cagr=bm["cagr"], b3_dd=bm["dd"], b3_REP=bm["REP"]))
    g = pl.DataFrame(rows).with_columns(((pl.col("cagr") - pl.col("b3_cagr")) * 100).alias("dc"),
                                        ((pl.col("dd") - pl.col("b3_dd")) * 100).alias("ddd"),
                                        ((pl.col("REP") - pl.col("b3_REP")) * 100).alias("drep"))
    g.write_csv(HERE / "k_grid.csv")
    s = (g.group_by("k").agg(((pl.col("dc") > 0) & (pl.col("ddd") > 0)).sum().alias("n_dual"),
         pl.col("dc").median().alias("med_dCAGR"), pl.col("dc").min().alias("min_dCAGR"),
         pl.col("ddd").median().alias("med_dDD"), pl.col("ddd").min().alias("min_dDD"),
         pl.col("drep").median().alias("med_dREP"), (pl.col("viol") > 0).sum().alias("n_cond_tail_viol"),
         pl.col("cuts").sum().alias("cuts")).sort("k"))
    pl.Config.set_tbl_rows(40)
    pl.Config.set_tbl_cols(12)
    pl.Config.set_tbl_width_chars(220)
    print(s)
    kb = float(s.sort(["n_dual", "min_dDD"], descending=True)["k"][0])
    print("chosen k", kb)
    d = g.filter(pl.col("k") == kb).select("basis", "slip", "capital", (pl.col("cagr") * 100).round(2), (pl.col("b3_cagr") * 100).round(2),
                                          (pl.col("dd") * 100).round(2), (pl.col("b3_dd") * 100).round(2), "dc", "ddd", "drep", "cuts", "viol")
    print(d)
    print("B3 cuts per cond:", [v[1] for v in base.values()])
    (HERE / "result.json").write_text(json.dumps(dict(caps=caps, chosen_k=kb, summary=s.to_dicts(), equiv_maxdiff=md), indent=1, default=str))


if __name__ == "__main__":
    main()
