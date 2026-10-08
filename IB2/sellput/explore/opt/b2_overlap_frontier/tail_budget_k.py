import json, polars as pl
import run as R, tail_budget as T
from run import gl
off = gl.Offline()
R.IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM"); R.SPY_MULTI = off.spy_multi
sym = {n: off.streams[n].sym for n in off.tier}
cal = off.calendar()
spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
caps = json.load(open("tail_budget.json"))["caps"]
rows = []
for slip in gl.SLIPS:
    tr = off.flatten(off.load_streams(slip))
    for mode in gl.SIZING_MODES:
        for cap in gl.CAPITALS:
            b = off.report(R.simulate(tr, cal, cap, mode)[0])
            for k in (1.0, 1.05, 1.1, 1.14, 1.2, 1.3, 1.5, 2.0):
                eq, w, cut = T.sim(tr, cal, cap, spot, sym, mode, k=k, caps=caps, track=True)
                r = off.report(eq)
                rows.append(dict(k=k, capital=cap, slip=slip, mode=mode, dcagr=(r["cagr"]-b["cagr"])*100, ddd=(r["dd"]-b["dd"])*100,
                                 dREP=(r["REP"]-b["REP"])*100, dIS=(r["IS"]-b["IS"])*100, dual=r["cagr"]>b["cagr"] and r["dd"]>b["dd"], cuts=cut))
d = pl.DataFrame(rows); d.write_csv("tail_budget_k.csv")
pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(200)
print(d.group_by("k").agg(pl.col("dual").sum().alias("n_dual"), pl.col("dcagr").min().round(2), pl.col("ddd").min().round(2), pl.col("ddd").median().round(2), pl.col("dREP").min().round(1), pl.col("dIS").min().round(1), pl.col("cuts").median()).sort("k"))
print(d.filter((pl.col("k")==1.14)).select("capital","slip","mode",pl.col("dcagr").round(2),pl.col("ddd").round(2),"dual"))
