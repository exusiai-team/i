"""Steps 5-6: head-to-head, matched-DD, neighbourhood, gross far-tail comparison, net-cap-scale sensitivity.
Candidates: B4N(1.00) [only the budget changes] and B4N(1.06) [best n_pos / closest DD]; NEITHER passes the pre-registered rule
(see selection.csv), so the neighbourhood / tail numbers are informational.
Usage: python -B step6.py [h2h|nb|tail|sens]
"""
from __future__ import annotations

import json
import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

CANDS = (1.00, 1.06)


def _caps():
    import r2lib as R
    return {int(k): tuple(v) for k, v in json.loads((R.OUT / "net_caps.json").read_text())["net_caps"].items()}


def nb_job(args):
    import r2lib as R
    from r2lib import Gates, S, metrics, tier_defs
    from robust import draws, scale_caps
    kind, k, capital, slip, i, wi, cs = args
    d, w = tier_defs("B4")
    if kind == "B4":
        caps, net = scale_caps(S.TAIL_CAP["B4"], cs), False
    else:
        caps, net = scale_caps(_caps(), cs), True
    eq, done, cut = R.run_net(d, wi, slip, capital, Gates(), R.SCEN, caps, net=net)
    return dict(kind=kind, k=k, capital=capital, slip=slip, i=i, cuts=int(cut), **metrics(eq))


def tail_job(args):
    import r2lib as R
    from r2lib import Gates, S, tier_defs
    kind, k, basis, slip, cap = args
    d, w = tier_defs("B4")
    sym = {n: S.STREAMS[n].sym for n in w}
    if kind == "B4":
        wk, caps, net = w, S.TAIL_CAP["B4"], False
    else:
        wk, caps, net = R.scale_w(w, k), _caps(), True
    eq, done, cut = R.run_net(d, wk, slip, cap, Gates(basis=basis), R.SCEN, caps, net=net)
    prev = R.prev_equity(eq, cap)
    return {wd: (R.book_worst_net(done, R.CAL, R.SPOT, sym, R.SCEN, prev, weekdays={wd}, net=False),
                 R.book_worst_net(done, R.CAL, R.SPOT, sym, R.SCEN, prev, weekdays={wd}, net=True)) for wd in (0, 4)}


def sens_job(args):
    import r2lib as R
    from r2lib import Gates, S, metrics, tier_defs
    k, cs, basis, slip, cap = args
    d, w = tier_defs("B4")
    caps = {wd: tuple(c * cs for c in v) for wd, v in _caps().items()}
    eq, done, cut = R.run_net(d, R.scale_w(w, k), slip, cap, Gates(basis=basis), R.SCEN, caps, net=True)
    return dict(k=k, capscale=cs, basis=basis, slip=slip, capital=cap, cuts=int(cut), **metrics(eq))


def h2h():
    import r2lib as R
    d = pl.read_csv(R.OUT / "points.csv")
    cols = ["kind", "k", "basis", "slip", "capital", "cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "cuts"]
    x = d.filter(((pl.col("kind") == "B4")) | ((pl.col("kind") == "B4N") & pl.col("k").is_in(CANDS))).select(cols)
    x = x.sort("capital", "basis", "slip", "kind", "k")
    x.write_csv(R.OUT / "head_to_head.csv")
    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(250)
    r = x.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5)).with_columns(
        *(pl.col(c).mul(100).round(1) for c in ("cagr", "P0", "DEV", "REP", "REP_dd", "worst_m")), pl.col("dd").mul(100).round(2),
        pl.col("calmar").round(1), pl.col("sharpe").round(2))
    print(r)
    # all-12 comparison
    b = d.filter(pl.col("kind") == "B4")
    for k in CANDS:
        n = d.filter((pl.col("kind") == "B4N") & (pl.col("k") == k)).join(b, on=["basis", "slip", "capital"], suffix="_b")
        print(f"B4N({k}) vs B4 over 12: cagr higher {int((n['cagr'] > n['cagr_b']).sum())}, dd shallower-or-equal "
              f"{int((n['dd'] >= n['dd_b']).sum())}, both {int(((n['cagr'] > n['cagr_b']) & (n['dd'] >= n['dd_b'])).sum())}, "
              f"calmar higher {int((n['calmar'] > n['calmar_b']).sum())}, sharpe higher {int((n['sharpe'] > n['sharpe_b']).sum())}, "
              f"REP higher {int((n['REP'] > n['REP_b']).sum())}; mean dCAGR {float((n['cagr'] - n['cagr_b']).mean()) * 100:+.1f}pp "
              f"mean dDD {float((n['dd'] - n['dd_b']).mean()) * 100:+.2f}pp")
    # matched DD: B4N k whose 25k README 0.5 dd is closest to but not deeper than B4's
    m = d.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    b0 = m.filter(pl.col("kind") == "B4").row(0, named=True)
    c = m.filter((pl.col("kind") == "B4N") & (pl.col("dd") >= b0["dd"]))
    print(f"matched-DD: B4 {b0['cagr']:.1%}/{b0['dd']:.2%}; B4N with dd not deeper: {c.height} candidates", c.select("k", "cagr", "dd").to_dicts())
    near = m.filter(pl.col("kind") == "B4N").with_columns((pl.col("dd") - b0["dd"]).abs().alias("gap")).sort("gap").head(3)
    print("closest by |dd gap|:", near.select("k", "cagr", "dd").to_dicts())


def nb():
    import r2lib as R
    from r2lib import S, tier_defs
    from robust import draws
    d, w = tier_defs("B4")
    jobs = []
    for capital in (25_000, 1_000_000):
        for i, (wi, cs) in enumerate(draws(w, 40)):
            jobs.append(("B4", 1.0, capital, 0.5, i, wi, cs))
        for k in CANDS:
            for i, (wi, cs) in enumerate(draws(R.scale_w(w, k), 40)):
                jobs.append(("B4N", k, capital, 0.5, i, wi, cs))
    with Pool(6) as p:
        rows = p.map(nb_job, jobs, chunksize=4)
    df = pl.DataFrame(rows)
    df.write_csv(R.OUT / "nb_draws.csv")
    out = []
    for (kind, k, capital), g in df.group_by(["kind", "k", "capital"]):
        out.append(dict(kind=kind, k=k, capital=capital, point_cagr=float(g.filter(pl.col("i") == 0)["cagr"][0]),
                        point_dd=float(g.filter(pl.col("i") == 0)["dd"][0]),
                        n_cagr_med=g["cagr"].median(), n_dd_med=g["dd"].median(), n_calmar_med=g["calmar"].median(),
                        n_dd_p10=g["dd"].quantile(0.10), n_calmar_p10=g["calmar"].quantile(0.10), n_REP_med=g["REP"].median(),
                        n_REPdd_med=g["REP_dd"].median(), n_sharpe_med=g["sharpe"].median()))
    s = pl.DataFrame(out).sort("capital", "kind", "k")
    s.write_csv(R.OUT / "nb_summary.csv")
    with pl.Config(tbl_cols=20, tbl_width_chars=250, float_precision=3):
        print(s)
    # paired against B4 on the same draw (draws index i; weights differ by k so pairing is by random numbers)
    for capital in (25_000, 1_000_000):
        b = df.filter((pl.col("kind") == "B4") & (pl.col("capital") == capital)).sort("i")
        for k in CANDS:
            n = df.filter((pl.col("kind") == "B4N") & (pl.col("k") == k) & (pl.col("capital") == capital)).sort("i")
            print(f"paired cap {capital} k {k}: calmar better {float((n['calmar'].to_numpy() > b['calmar'].to_numpy()).mean()):.2f}, "
                  f"dd shallower {float((n['dd'].to_numpy() > b['dd'].to_numpy()).mean()):.2f}, cagr higher "
                  f"{float((n['cagr'].to_numpy() > b['cagr'].to_numpy()).mean()):.2f}")


def tail():
    import r2lib as R
    jobs = [("B4", 1.0, b, s, c) for b, s, c in R.COND12] + [("B4N", k, b, s, c) for k in CANDS for b, s, c in R.COND12]
    with Pool(6) as p:
        res = p.map(tail_job, jobs)
    n = len(R.COND12)
    labels = [("B4", 1.0)] + [("B4N", k) for k in CANDS]
    from r2lib import S
    cap = S.TAIL_CAP["B4"]
    rows = []
    for li, lab in enumerate(labels):
        part = res[li * n:(li + 1) * n]
        for wd in (0, 4):
            for gi, gname in ((0, "gross"), (1, "net")):
                worst = [min(r[wd][gi][j] for r in part) for j in range(len(R.SCEN))]
                for j, (sc, v) in enumerate(zip(R.SCEN, worst)):
                    rows.append(dict(kind=lab[0], k=lab[1], wd=wd, measure=gname, scen=f"{sc[0]:.3g}/{sc[1]:.3g}", worst=-v,
                                     b4_cap=cap[wd][j]))
    df = pl.DataFrame(rows)
    df.write_csv(R.OUT / "tail_check.csv")
    lines = []
    for wd, nm in ((4, "Friday group"), (0, "Monday group")):
        lines.append(f"{nm}: GROSS worst book / equity, min over 12 conditions (positive = loss as fraction of equity)")
        lines.append(f"{'scen(IWM/SPY)':14s} {'B4cap':>7s} {'B4':>7s} " + " ".join(f"{'B4N'+str(k):>8s}" for k in CANDS) + "  dN(1.00)  dN(1.06)")
        for j, sc in enumerate(R.SCEN):
            sn = f"{sc[0]:.3g}/{sc[1]:.3g}"
            g = lambda kind, k: float(df.filter((pl.col("kind") == kind) & (pl.col("k") == k) & (pl.col("wd") == wd) & (pl.col("measure") == "gross") & (pl.col("scen") == sn))["worst"][0])  # noqa: E731
            b4 = g("B4", 1.0)
            vals = [g("B4N", k) for k in CANDS]
            lines.append(f"{sn:14s} {cap[wd][j]:7.3f} {b4:7.3f} " + " ".join(f"{v:8.3f}" for v in vals) + "  " + "  ".join(f"{v - b4:+8.3f}" for v in vals))
    txt = "\n".join(lines)
    (R.OUT / "tail_check.txt").write_text(txt, encoding="utf-8")
    print(txt)


def sens():
    import r2lib as R
    ks = (0.90, 1.00, 1.10)
    css = (0.80, 0.90, 1.00, 1.10, 1.20)
    jobs = [(k, cs, b, s, c) for k in ks for cs in css for b, s, c in R.COND12]
    with Pool(6) as p:
        rows = p.map(sens_job, jobs, chunksize=4)
    df = pl.DataFrame(rows)
    df.write_csv(R.OUT / "sens_capscale.csv")
    pts = pl.read_csv(R.OUT / "points.csv")
    from grid import frontier_dd
    out = []
    for (k, cs), g in df.group_by(["k", "capscale"]):
        gains = []
        for r in g.iter_rows(named=True):
            f = pts.filter((pl.col("kind") == "B4s") & (pl.col("basis") == r["basis"]) & (pl.col("slip") == r["slip"]) & (pl.col("capital") == r["capital"]))
            fd = frontier_dd(list(zip(f["cagr"], f["dd"])), r["cagr"])
            gains.append(None if fd is None else (r["dd"] - fd) * 100)
        gg = [x for x in gains if x is not None]
        out.append(dict(k=k, capscale=cs, n_pos=sum(x > 0 for x in gg), n_valid=len(gg), min_gain=min(gg), med_gain=float(np.median(gg))))
    s = pl.DataFrame(out).sort("k", "capscale")
    s.write_csv(R.OUT / "sens_capscale_summary.csv")
    with pl.Config(tbl_rows=40, float_precision=2):
        print(s)


if __name__ == "__main__":
    what = sys.argv[1:] or ["h2h", "nb", "tail", "sens"]
    for w in what:
        print("=====", w)
        globals()[w if w != "tail" else "tail"]()
