"""Steps 2-5: net caps, B4N(k) grid vs pure-leverage frontier B4s(k'), selection, head-to-head.
Usage: python -B grid.py  (writes out/*.csv, out/net_caps.json, out/select.json)
"""
from __future__ import annotations

import json
from multiprocessing import Pool

import numpy as np
import polars as pl

KN = sorted({round(0.90 + 0.04 * i, 2) for i in range(13)} | {1.00})          # 0.90 .. 1.38 (+1.00); 1.40 added below
KN = sorted(set(KN) | {1.40})
KF = [round(0.70 + 0.02 * i, 2) for i in range(41)]                           # 0.70 .. 1.50


def worst_books(args):
    import r2lib as R
    from r2lib import Gates, S, lib, tail, tier_defs
    basis, slip, cap = args
    d, w = tier_defs("B4")
    eq, done, _ = R.run_net(d, w, slip, cap, Gates(basis=basis), R.SCEN, S.TAIL_CAP["B4"], net=False)
    prev = R.prev_equity(eq, cap)
    sym = {n: S.STREAMS[n].sym for n in w}
    return {(wd, net): R.book_worst_net(done, R.CAL, R.SPOT, sym, R.SCEN, prev, weekdays={wd}, net=net)
            for wd in (0, 4) for net in (False, True)}


def point(args):
    import r2lib as R
    from r2lib import Gates, S, metrics, tier_defs
    kind, k, basis, slip, cap, caps = args
    d, w = tier_defs("B4")
    if kind == "B4s":
        wk, ck, net = R.scale_w(w, k), {wd: tuple(c * k for c in v) for wd, v in S.TAIL_CAP["B4"].items()}, False
    elif kind == "B4N":
        wk, ck, net = R.scale_w(w, k), caps, True
    else:  # B4 with gross caps, k=1
        wk, ck, net = w, S.TAIL_CAP["B4"], False
    eq, done, cut = R.run_net(d, wk, slip, cap, Gates(basis=basis), R.SCEN, ck, net=net)
    return dict(kind=kind, k=k, basis=basis, slip=slip, capital=cap, cuts=int(cut), peak_util=float(eq["util"].max()),
                **metrics(eq))


def main():
    import r2lib as R
    from r2lib import S
    with Pool(6) as pool:
        ws = pool.map(worst_books, R.COND12)
        res = {}
        for wd in (0, 4):
            for net in (False, True):
                res[(wd, net)] = [min(x[(wd, net)][j] for x in ws) for j in range(len(R.SCEN))]
        gross_caps = {wd: R.round_caps(res[(wd, False)]) for wd in (0, 4)}
        net_caps = {wd: R.round_caps(res[(wd, True)]) for wd in (0, 4)}
        official = {wd: tuple(S.TAIL_CAP["B4"][wd]) for wd in (0, 4)}
        print("official B4 caps   ", official)
        print("gross worst rounded", gross_caps, "(matches official:", gross_caps == official, ")")
        print("net   worst rounded", net_caps)
        (R.OUT / "net_caps.json").write_text(json.dumps(dict(scen=R.SCEN, official=official, gross_worst=gross_caps, net_caps=net_caps,
                                                           raw_gross=res_str(res, False), raw_net=res_str(res, True)), indent=1))
        jobs = [("B4", 1.0, b, s, c, None) for b, s, c in R.COND12]
        jobs += [("B4s", k, b, s, c, None) for k in KF for b, s, c in R.COND12]
        jobs += [("B4N", k, b, s, c, net_caps) for k in KN for b, s, c in R.COND12]
        rows = pool.map(point, jobs, chunksize=4)
    df = pl.DataFrame(rows)
    df.write_csv(R.OUT / "points.csv")
    analyse(df)


def res_str(res, net):
    return {str(wd): res[(wd, net)] for wd in (0, 4)}


def frontier_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def analyse(df):
    import r2lib as R
    rows = []
    for (b, s, c), g in df.group_by(["basis", "slip", "capital"]):
        front = [(r["cagr"], r["dd"]) for r in g.filter(pl.col("kind") == "B4s").iter_rows(named=True)]
        for r in g.filter(pl.col("kind") == "B4N").iter_rows(named=True):
            fd = frontier_dd(front, r["cagr"])
            rows.append(dict(k=r["k"], basis=b, slip=s, capital=c, cagr=r["cagr"], dd=r["dd"], frontier_dd=fd,
                             gain_pp=None if fd is None else (r["dd"] - fd) * 100, cuts=r["cuts"]))
    g = pl.DataFrame(rows).sort("k", "basis", "slip", "capital")
    g.write_csv(R.OUT / "frontier_gain.csv")
    s = (g.group_by("k").agg((pl.col("gain_pp") > 0).sum().alias("n_pos"), pl.col("gain_pp").is_null().sum().alias("n_off"),
                             pl.col("gain_pp").min().alias("min_gain"), pl.col("gain_pp").median().alias("med_gain"))
         .sort("k"))
    s.write_csv(R.OUT / "selection.csv")
    pl.Config.set_tbl_rows(60)
    print(s)
    ok = s.filter(pl.col("n_pos") == 12)
    k_star = float(ok.sort("min_gain", descending=True)["k"][0]) if ok.height else None
    print("k* =", k_star)
    (R.OUT / "select.json").write_text(json.dumps(dict(k_star=k_star, table=s.to_dicts())))


if __name__ == "__main__":
    main()
