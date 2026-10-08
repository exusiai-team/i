"""R1-6：让 B4L 在细跌幅网格上逐点不劣于 B4（与 B3 对 B2 同一做法）。

1. 细网格 SCEN_FINE：IWM、SPY 同跌 1%–12%（步长 0.5%）、IWM 跌 x / SPY 跌 x/2（2%–8%）、IWM 跌 1% / SPY 跌 2–4%，并入原 11 个情景。
2. 上限 = B4 在 12 个条件（3 资金 × 2 slip × 2 日历）下、周五组与周一组各自的账本历史最坏值，向上取到 1bp。
   所以 B4 自己永远不会被这套上限削；B4L 每个情景都不超过 B4 出现过的最坏值。
3. 输出 B4L_dom 的点（12 个条件）与邻域（6 个条件 × 80 次），以及上限表 out/dominance_caps.json。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B dominance.py
"""
from __future__ import annotations

import json
from multiprocessing import Pool

import numpy as np
import polars as pl

SAME = tuple(round(0.01 + 0.005 * i, 4) for i in range(23))
SCEN_FINE = tuple(dict.fromkeys(
    [(x, x) for x in SAME] + [(x, x / 2) for x in (0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08)]
    + [(0.01, 0.02), (0.01, 0.03), (0.01, 0.04)]
    + [tuple(s) for s in ((0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.10, 0.10), (0.12, 0.12),
                          (0.02, 0.01), (0.04, 0.02), (0.06, 0.03), (0.01, 0.03))]))
COND12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
COND6 = [(c, s) for c in (25_000, 100_000, 1_000_000) for s in (0.5, 1.0)]


def b4_worst(args):
    import tail
    from lib import CAL, SPOT, S, Gates, run, tier_defs
    basis, slip, cap = args
    d, w = tier_defs("B4")
    eq, done, _ = run(d, w, slip, cap, Gates(basis=basis), S.tail_scen("B4"), S.TAIL_CAP["B4"])
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    return {wd: tail.book_worst(done, CAL, SPOT, sym, SCEN_FINE, prev, weekdays={wd}) for wd in (0, 4)}


def point(args):
    from lib import Gates, metrics, run, tier_defs
    tier, basis, slip, cap, caps = args
    d, w = tier_defs(tier)
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), SCEN_FINE, caps)
    return dict(tier=tier, basis=basis, slip=slip, capital=cap, cuts=cut, **metrics(eq))


def nb(args):
    from lib import S, tier_defs
    from robust import draws, scale_caps
    import tail
    from lib import CAL, SPOT, metrics, trades
    tier, cap, slip, caps, scen = args
    d, w = tier_defs(tier)
    out = []
    for wi, k in draws(w, 80):
        tr, sym = trades(d, wi, slip)
        eq, _, _ = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, scen, scale_caps(caps, k))
        out.append(metrics(eq.with_columns(pl.col("equity") / cap)))
    return tier, cap, slip, out


def main():
    from lib import OUT, S
    with Pool(8) as pool:
        ws = pool.map(b4_worst, COND12)
        worst = {wd: [min(x[wd][j] for x in ws) for j in range(len(SCEN_FINE))] for wd in (0, 4)}
        caps = {wd: tuple(float(np.floor(-v * 1e4) / 1e4 + 1e-4) for v in worst[wd]) for wd in (0, 4)}
        (OUT / "dominance_caps.json").write_text(json.dumps({"scen": SCEN_FINE, "caps": caps}, indent=1))
        pts = pool.map(point, [(t, b, s, c, caps) for t in ("B4", "B4L") for b, s, c in COND12])
        nbs = pool.map(nb, [(t, c, s, caps, SCEN_FINE) for t in ("B4L",) for c, s in COND6]
                       + [("B4", c, s, S.TAIL_CAP["B4"], S.tail_scen("B4")) for c, s in COND6])
    p = pl.DataFrame(pts)
    p.write_csv(OUT / "dominance_points.csv")
    a = p.filter(pl.col("tier") == "B4").drop("tier")
    b = p.filter(pl.col("tier") == "B4L").drop("tier")
    j = a.join(b, on=["basis", "slip", "capital"], suffix="_L")
    print("B4 under fine caps never cut:", int(a["cuts"].sum()), "vs official cuts unknown here")
    print(j.select("basis", "slip", "capital", (pl.col("cagr") * 100).round(1), (pl.col("cagr_L") * 100).round(1),
                   (pl.col("dd") * 100).round(2), (pl.col("dd_L") * 100).round(2), pl.col("sharpe").round(2),
                   pl.col("sharpe_L").round(2), (pl.col("REP_L") * 100).round(0), "cuts", "cuts_L"))
    print("dual", int(((j["cagr_L"] > j["cagr"]) & (j["dd_L"] > j["dd"])).sum()), "cagr+", int((j["cagr_L"] > j["cagr"]).sum()),
          "dd+", int((j["dd_L"] > j["dd"]).sum()), "calmar+", int((j["calmar_L"] > j["calmar"]).sum()),
          "sharpe+", int((j["sharpe_L"] > j["sharpe"]).sum()))
    R = {(t, c, s): o for t, c, s, o in nbs}
    rows = []
    for c, s in COND6:
        x, y = R[("B4", c, s)], R[("B4L", c, s)]
        cal = lambda o: np.array([m["calmar"] for m in o])  # noqa: E731
        dd = lambda o: np.array([m["dd"] for m in o])  # noqa: E731
        cg = lambda o: np.array([m["cagr"] for m in o])  # noqa: E731
        rows.append(dict(capital=c, slip=s, b4_cal=np.median(cal(x[1:])), l_cal=np.median(cal(y[1:])),
                         b4_cal_p10=np.quantile(cal(x[1:]), .1), l_cal_p10=np.quantile(cal(y[1:]), .1),
                         b4_dd=np.median(dd(x[1:])), l_dd=np.median(dd(y[1:])), b4_dd_p10=np.quantile(dd(x[1:]), .1),
                         l_dd_p10=np.quantile(dd(y[1:]), .1), b4_cagr=np.median(cg(x[1:])), l_cagr=np.median(cg(y[1:])),
                         pair_cal=float((cal(y[1:]) > cal(x[1:])).mean()), pair_dd=float((dd(y[1:]) > dd(x[1:])).mean())))
    n = pl.DataFrame(rows)
    n.write_csv(OUT / "dominance_nb.csv")
    with pl.Config(tbl_cols=16, tbl_width_chars=230, float_precision=3):
        print(n)


if __name__ == "__main__":
    main()
