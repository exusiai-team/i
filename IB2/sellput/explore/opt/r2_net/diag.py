"""Step 7: on the B4 (gross) path, at every tail-budget sizing decision compute the units the gross caps allow and the units
the net caps would allow for the same book state. Where do they differ (credit/width, VIX)?
Usage: python -B diag.py  -> out/diag_orders.csv, out/diag_summary.txt
"""
from __future__ import annotations

import json

import numpy as np
import polars as pl

import r2lib as R
from r2lib import Gates, S, lib, tail, tier_defs


def diag_run(trades, cal, capital, sym_of, scen, caps_g, caps_n, sig):
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    open_pos, rec = [], []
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
        wd = t.weekday()
        cg = caps_g.get(wd)
        cn = caps_n.get(wd)
        sh = bg = bn = None
        if cg is not None and todays:
            sh = tail.shocked({s: R.SPOT[s][t] for s in ("IWM", "SPY")}, scen)
            bg = [sum(u * tail.unit_payoff(R._legs(tr), x[sym_of[tr.info["stream"]]]) for tr, u, k in open_pos) for x in sh]
            bn = [sum(u * (tail.unit_payoff(R._legs(tr), x[sym_of[tr.info["stream"]]]) + tr.info["V"][k - 1]) for tr, u, k in open_pos)
                  for x in sh]
        for tr in todays:
            u = np.floor(0.1 * tr.info["w"] * eq / tr.risk)
            room = eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            u0 = u
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pg = [tail.unit_payoff(R._legs(tr), x[s]) for x in sh]
                pn = [p + tr.info["V"][0] for p in pg]
                ug = tail.cap_units(u, pg, bg, cg, eq)
                un = tail.cap_units(u, pn, bn, cn, eq)
                W = tr.risk - tr.cost0
                v = tr.info["V"][0]
                sg = sig.get(t) or {}
                rec.append(dict(t0=t, wd=wd, stream=tr.info["stream"], u0=u0, ug=ug, un=un, credit_w=-tr.cost0 / W,
                                mid_credit_w=v / W, vix=sg.get("vix"), eq=eq, risk=tr.risk,
                                gross_bind=int(ug < u0), net_bind=int(un < u0)))
                u = ug
            if u <= 0:
                continue
            if sh is not None:
                bg = [b + u * p for b, p in zip(bg, pg)]
                bn = [b + u * p for b, p in zip(bn, pn)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
    return pl.DataFrame(rec)


def main():
    d, w = tier_defs("B4")
    net_caps = {int(k): tuple(v) for k, v in json.loads((R.OUT / "net_caps.json").read_text())["net_caps"].items()}
    tr, sym = R.trades_m(d, w, 0.5, Gates())
    sig = lib._sig()
    df = diag_run(tr, R.CAL, 25_000, sym, R.SCEN, S.TAIL_CAP["B4"], net_caps, sig)
    df = df.with_columns((pl.col("un") - pl.col("ug")).alias("du"), ((pl.col("un") - pl.col("ug")) / pl.col("u0").clip(lower_bound=1)).alias("rel"))
    df.write_csv(R.OUT / "diag_orders.csv")
    out = []
    P = out.append
    P(f"orders at budget days: {df.height}; gross-bound {int(df['gross_bind'].sum())}, net-bound {int(df['net_bind'].sum())}")
    P(f"net > gross units: {int((df['du'] > 0).sum())}, net < gross: {int((df['du'] < 0).sum())}, equal: {int((df['du'] == 0).sum())}")
    P(f"total units  gross {df['ug'].sum():.0f}  net {df['un'].sum():.0f}  requested {df['u0'].sum():.0f}")
    for name, flt in (("net>gross", pl.col("du") > 0), ("net<gross", pl.col("du") < 0), ("equal", pl.col("du") == 0)):
        g = df.filter(flt)
        P(f"{name:10s} n={g.height:4d} credit/width {g['credit_w'].mean():.3f} vix {g['vix'].mean():.1f} "
          f"avg du {g['du'].mean():.2f} avg rel {g['rel'].mean():.3f}")
    P("by stream (n, net>gross, net<gross, mean rel diff, mean credit/width):")
    for s, g in df.group_by("stream"):
        P(f"  {s[0]:14s} {g.height:4d} {int((g['du'] > 0).sum()):4d} {int((g['du'] < 0).sum()):4d} {g['rel'].mean():+.3f} {g['credit_w'].mean():.3f}")
    # does the relative difference track premium richness / VIX
    ok = df.filter(pl.col("vix").is_not_null() & (pl.col("ug") + pl.col("un") > 0))
    cw, rel, vx = ok["credit_w"].to_numpy(), ok["rel"].to_numpy(), ok["vix"].to_numpy()
    P(f"corr(rel, credit/width) = {np.corrcoef(cw, rel)[0, 1]:+.3f}; corr(rel, vix) = {np.corrcoef(vx, rel)[0, 1]:+.3f}  (n={ok.height})")
    # within stream
    for s, g in ok.group_by("stream"):
        if g.height > 20 and g["rel"].std() > 0:
            P(f"  {s[0]:14s} within-stream corr(rel, credit/width) {np.corrcoef(g['credit_w'], g['rel'])[0, 1]:+.3f}  corr(rel, vix) {np.corrcoef(g['vix'], g['rel'])[0, 1]:+.3f}")
    q = ok.with_columns(pl.col("credit_w").qcut(4, labels=["Q1", "Q2", "Q3", "Q4"]).alias("q"))
    P("credit/width quartile -> mean rel diff (net-gross)/requested, share net>gross, share net<gross")
    for k, g in q.group_by("q"):
        P(f"  {k[0]}: n {g.height} cw {g['credit_w'].mean():.3f} rel {g['rel'].mean():+.3f} up {float((g['du'] > 0).mean()):.2f} down {float((g['du'] < 0).mean()):.2f}")
    v = ok.with_columns(pl.when(pl.col("vix") < 15).then(pl.lit("<15")).when(pl.col("vix") < 20).then(pl.lit("15-20"))
                        .when(pl.col("vix") < 25).then(pl.lit("20-25")).otherwise(pl.lit("25-30")).alias("vb"))
    P("VIX bucket -> mean rel diff, share up, share down")
    for k, g in v.group_by("vb"):
        P(f"  {k[0]:6s} n {g.height:4d} rel {g['rel'].mean():+.3f} up {float((g['du'] > 0).mean()):.2f} down {float((g['du'] < 0).mean()):.2f}")
    txt = "\n".join(out)
    (R.OUT / "diag_summary.txt").write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
