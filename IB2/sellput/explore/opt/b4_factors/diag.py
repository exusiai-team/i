"""b4 new-factor diagnostics + frozen tilts.  Run: python IB2/sellput/explore/opt/b4_factors/diag.py
Writes out/trade_factors.csv, out/diag.csv, out/tilt.csv. Offline, cached data only."""
from __future__ import annotations
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OPT = HERE.parent
sys.path.insert(0, str(OPT / "b3")); sys.path.insert(0, str(OPT))
import select_k as SK  # noqa: E402
import tail  # noqa: E402
import strategy as S  # noqa: E402

IS_END = date(2025, 9, 24)
FACS = ["skew", "term", "iv_rv", "pc_spread", "ret1", "gap", "intra", "iwm_spy_r5", "corr20", "range"]


def pick(g, right, target, tol):
    s = g.filter(pl.col("right") == right)
    if s.height == 0:
        return None
    s = s.with_columns((pl.col("ad") - target).abs().alias("e")).sort("e")
    r = s.row(0, named=True)
    return r["iv"] if r["e"] <= tol else None


def main():
    OUT.mkdir(exist_ok=True)
    env = SK.Env()
    trades = env.trades("readme", 0.5, 1.14)
    cal = list(env.cal)
    ci = {d: i for i, d in enumerate(cal)}
    feat = {}
    for s in ("IWM", "SPY"):
        p = env.off.yf_daily(s).sort("date")
        lr = pl.col("close").log().diff()
        feat[s] = p.with_columns(
            (pl.col("close") / pl.col("close").shift(1) - 1).alias("ret1"),
            (pl.col("open") / pl.col("close").shift(1) - 1).alias("gap"),
            (pl.col("close") / pl.col("open") - 1).alias("intra"),
            ((pl.col("high") - pl.col("low")) / pl.col("close")).alias("range"),
            (pl.col("close") / pl.col("close").shift(5) - 1).alias("r5"),
            (lr.rolling_std(20) * np.sqrt(252)).alias("rv20"),
            lr.alias("lr"))
    both = feat["IWM"].select("date", pl.col("lr").alias("li"), pl.col("r5").alias("ri")).join(
        feat["SPY"].select("date", pl.col("lr").alias("ls"), pl.col("r5").alias("rs")), on="date").sort("date")
    both = both.with_columns(pl.rolling_corr("li", "ls", window_size=20).alias("corr20"),
                             (pl.col("ri") - pl.col("rs")).alias("iwm_spy_r5"))
    bmap = {r["date"]: r for r in both.iter_rows(named=True)}
    fmap = {s: {r["date"]: r for r in f.iter_rows(named=True)} for s, f in feat.items()}
    chains, expl = {}, {}
    for sym in ("IWM", "SPY"):
        keys = {x.t0 for x in trades if env.sym[x.info["stream"]] == sym}
        d = pl.read_parquet(OPT / "_enriched" / f"{sym}_dte50.parquet").filter(
            pl.col("date").is_in(list(keys)) & pl.col("iv").is_finite() & (pl.col("iv") > 0) & pl.col("delta").is_finite())
        d = d.with_columns(pl.col("delta").abs().alias("ad"))
        chains[sym] = {(k[0], k[1]): g for k, g in d.partition_by(["date", "expiration"], as_dict=True, include_key=True).items()}
        expl[sym] = {}
        for (t, e) in chains[sym]:
            expl[sym].setdefault(t, []).append(e)
        for t in expl[sym]:
            expl[sym][t].sort()
    rows = []
    for x in trades:
        s = x.info["stream"]; sym = env.sym[s]; t = x.t0; e = x.legs[0].exp
        g = chains[sym].get((t, e))
        sk = tm = pc = ivrv = None
        if g is not None:
            p20 = pick(g, "P", 0.20, 0.08); c20 = pick(g, "C", 0.20, 0.08); a = pick(g, "P", 0.5, 0.15)
            if p20 and a: sk = p20 - a
            if p20 and c20: pc = p20 - c20
            ie = ci.get(e)
            if a and ie is not None and ie + 5 < len(cal):
                tgt = cal[ie + 5]
                e2 = next((z for z in expl[sym].get(t, []) if z >= tgt), None)
                g2 = chains[sym].get((t, e2)) if e2 else None
                a2 = pick(g2, "P", 0.5, 0.15) if g2 is not None else None
                if a2: tm = a - a2
            m = g.filter((pl.col("right") == "P") & ((pl.col("strike") - x.legs[0].strike).abs() < 1e-6))
            rv = fmap[sym][t]["rv20"]
            if m.height and rv and np.isfinite(rv): ivrv = m["iv"][0] / rv
        fm = fmap[sym][t]; bm = bmap.get(t, {})
        rows.append(dict(t0=t, stream=s, sym=sym, ret=float(np.sum(x.pnl)) / x.risk, skew=sk, term=tm, iv_rv=ivrv, pc_spread=pc,
                         ret1=fm["ret1"], gap=fm["gap"], intra=fm["intra"], range=fm["range"],
                         iwm_spy_r5=bm.get("iwm_spy_r5"), corr20=bm.get("corr20")))
    D = pl.DataFrame(rows, infer_schema_length=None).with_columns((pl.col("t0") <= IS_END).alias("IS"))
    D.write_csv(OUT / "trade_factors.csv")

    def welch(hi, lo):
        if len(hi) < 3 or len(lo) < 3: return float("nan")
        return (hi.mean() - lo.mean()) / np.sqrt(hi.var(ddof=1) / len(hi) + lo.var(ddof=1) / len(lo))

    out, promo, cuts = [], {}, {}

    def diag(z, fac, tag, cut=None):
        z = z.filter(pl.col(fac).is_not_null() & pl.col(fac).is_not_nan())
        isv = z.filter(pl.col("IS"))[fac]
        if isv.len() < 30: return None
        q1, q2 = cut if cut else (isv.quantile(1 / 3), isv.quantile(2 / 3))
        z = z.with_columns(pl.when(pl.col(fac) <= q1).then(0).when(pl.col(fac) <= q2).then(1).otherwise(2).alias("b"))
        res = {}
        for seg in (True, False):
            sg = z.filter(pl.col("IS") == seg)
            for b in (0, 1, 2):
                v = sg.filter(pl.col("b") == b)["ret"].to_numpy()
                out.append(dict(factor=fac, group=tag, seg="IS" if seg else "REP", bucket=b, n=len(v),
                                mean_pct=v.mean() * 100 if len(v) else np.nan, p_loss=(v < 0).mean() if len(v) else np.nan,
                                worst_pct=v.min() * 100 if len(v) else np.nan))
            hi = sg.filter(pl.col("b") == 2)["ret"].to_numpy(); lo = sg.filter(pl.col("b") == 0)["ret"].to_numpy()
            dd = (hi.mean() - lo.mean()) * 100 if len(hi) and len(lo) else np.nan
            res["IS" if seg else "REP"] = (dd, welch(hi, lo))
            out.append(dict(factor=fac, group=tag, seg="IS" if seg else "REP", bucket=-1, n=len(hi) + len(lo),
                            mean_pct=dd, p_loss=np.nan, worst_pct=welch(hi, lo)))
        return q1, q2, res

    for fac in FACS:
        r = diag(D, fac, "all")
        q1, q2, res = r
        cuts[fac] = (q1, q2)
        (dI, tI), (dR, tR) = res["IS"], res["REP"]
        promo[fac] = bool(dI == dI and dR == dR and np.sign(dI) == np.sign(dR) and abs(tI) >= 2.0 and abs(tR) >= 1.0)
        diag(D.filter(pl.col("stream").str.starts_with("iwm")), fac, "iwm1d", cuts[fac])
        diag(D.filter(pl.col("stream").str.starts_with("spy")), fac, "spy", cuts[fac])
    o = pl.DataFrame(out); o.write_csv(OUT / "diag.csv")
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(200)
    print("n trades", D.height, "IS", D.filter(pl.col("IS")).height)
    print("coverage:", {f: int(D[f].is_not_null().sum() - D[f].is_nan().sum()) for f in FACS})
    print(o.filter((pl.col("bucket") >= 0) & (pl.col("group") == "all")).with_columns(
        pl.col("mean_pct").round(2), pl.col("p_loss").round(3), pl.col("worst_pct").round(1)))
    print(o.filter(pl.col("bucket") == -1).select("factor", "group", "seg", pl.col("mean_pct").round(2).alias("hi_lo_pct"),
                                                  pl.col("worst_pct").round(2).alias("t"), "n"))
    print("cuts", cuts)
    print("PROMOTED", promo)

    tilt_rows = []
    for fac, ok in promo.items():
        if not ok: continue
        q1, q2 = cuts[fac]
        sgn = np.sign(o.filter((pl.col("factor") == fac) & (pl.col("group") == "all") & (pl.col("seg") == "IS")
                               & (pl.col("bucket") == -1))["mean_pct"][0])
        fav, unf = (2, 0) if sgn > 0 else (0, 2)
        val = {(r["t0"], r["stream"]): r[fac] for r in D.iter_rows(named=True)}

        def bk(v):
            if v is None or v != v: return 1
            return 0 if v <= q1 else 1 if v <= q2 else 2
        for basis in SK.BASES:
            for slip in (0.5, 1.0):
                trs = env.trades(basis, slip, 1.14)

                def mk(mf, mu):
                    res = []
                    for x in trs:
                        b = bk(val.get((x.t0, x.info["stream"])))
                        m = mf if b == fav else mu if b == unf else 1.0
                        res.append(replace(x, info={**x.info, "w": x.info["w"] * m}))
                    return res
                for cap in (25_000, 100_000, 1_000_000):
                    b3 = env.metrics(env.run(basis, slip, cap, 1.14, S.TAIL_CAP["B3"])[0])
                    for name, tt in (("tilt", mk(1.25, 0.80)), ("skip", mk(1.0, 0.0))):
                        eq = tail.portfolio_tail(tt, env.cal, 0.1, cap, env.spot, env.sym, S.TAIL_SCEN,
                                                 S.TAIL_CAP["B3"])[0].with_columns(pl.col("equity") / cap)
                        m = env.metrics(eq)
                        tilt_rows.append(dict(factor=fac, variant=name, basis=basis, slip=slip, capital=cap, cagr=m["cagr"],
                                              dd=m["dd"], REP=m["REP"], b3_cagr=b3["cagr"], b3_dd=b3["dd"], b3_REP=b3["REP"],
                                              dual=bool(m["cagr"] > b3["cagr"] and m["dd"] > b3["dd"])))
    if tilt_rows:
        T = pl.DataFrame(tilt_rows); T.write_csv(OUT / "tilt.csv")
        print(T.group_by("factor", "variant").agg(
            pl.col("dual").sum().alias("n_dual"),
            ((pl.col("cagr") - pl.col("b3_cagr")) * 100).median().round(2).alias("med_dcagr"),
            ((pl.col("cagr") - pl.col("b3_cagr")) * 100).min().round(2).alias("min_dcagr"),
            ((pl.col("dd") - pl.col("b3_dd")) * 100).median().round(2).alias("med_ddd"),
            ((pl.col("dd") - pl.col("b3_dd")) * 100).min().round(2).alias("min_ddd"),
            ((pl.col("REP") - pl.col("b3_REP")) * 100).median().round(2).alias("med_dREP")).sort("factor", "variant"))
    else:
        print("no promoted factor; no tilt run")


if __name__ == "__main__":
    main()
