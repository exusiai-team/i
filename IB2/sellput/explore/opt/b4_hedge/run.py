import itertools, json, sys
import numpy as np, polars as pl
import hedge as H, strategy as S, tail, select_k as SK
env = H.HEnv(); BASES = ("readme", "patched"); SLIPS = (0.5, 1.0); CAPS = (25_000, 100_000, 1_000_000)
SC = SK.TAIL_SCEN + H.OOG
CAPB = S.TAIL_CAP["B3"]
def met(eq): return env.metrics(eq)
def worst(done, eq, cap):
    prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    return {wd: tail.book_worst(done, env.cal, env.spot, env.sym2, SC, prev, weekdays={wd}) for wd in (4, 0)}
# coverage
cov = []
for sym, m in itertools.product(("IWM", "SPY"), (0.05, 0.07)):
    for basis, slip in itertools.product(BASES, SLIPS):
        st = {}; h = env.hedges(basis, slip, sym, m, st)
        ent = [x.info["entry"] for x in h.values()]; dm = [x.info["delta_m"] for x in h.values()]
        cov.append(dict(sym=sym, m=m, basis=basis, slip=slip, **st, avg_entry=np.mean(ent), avg_strike_m=np.mean(dm),
                        frac_itm=np.mean([x.pnl[1] > -x.info["entry"]*0 and x.pnl[1] > -1e9 and (x.pnl[1] + 0) > (-x.risk) for x in h.values()])))
pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(220)
print(pl.DataFrame(cov).drop("frac_itm"))
base = {}
for basis, slip, cap in itertools.product(BASES, SLIPS, CAPS):
    eq, done, cut = env.run(basis, slip, cap, 1.14, CAPB)
    base[(basis, slip, cap)] = (met(eq), cut, worst(done, eq, cap))
rows = []
for sym, m, p, k in itertools.product(("IWM", "SPY"), (0.05, 0.07), (0.001, 0.002, 0.004), (1.14, 1.20, 1.26, 1.32)):
    for basis, slip, cap in itertools.product(BASES, SLIPS, CAPS):
        eq, done, cut, hsp = env.runh(basis, slip, cap, k, sym, m, p)
        mm = met(eq); b = base[(basis, slip, cap)][0]
        yrs = (env.cal[-1] - env.cal[0]).days / 365.25
        meq = eq["equity"].mean() * cap
        hp = sum(u * (tr.pnl.sum()) for tr, u in done if tr.info.get("hedge"))
        nh = sum(1 for tr, u in done if tr.info.get("hedge"))
        w = worst(done, eq, cap)
        rows.append(dict(sym=sym, m=m, p=p, k=k, basis=basis, slip=slip, cap=cap,
                         dcagr=(mm["cagr"] - b["cagr"]) * 100, ddd=(mm["dd"] - b["dd"]) * 100,
                         drep=(mm["REP"] - b["REP"]) * 100, dis=(mm["IS"] - b["IS"]) * 100,
                         cagr=mm["cagr"], dd=mm["dd"], cuts=cut,
                         prem_pct_yr=hsp / meq / yrs * 100, hedge_pnl_pct_yr=hp / meq / yrs * 100, nh=nh,
                         w4=w[4], w0=w[0]))
df = pl.DataFrame(rows)
df.drop("w4", "w0").write_csv("grid.csv")
import pickle; pickle.dump((rows, {k: v for k, v in base.items()}), open("grid.pkl", "wb"))
# also baseline cuts for cuts-avoided
bc = pl.DataFrame([dict(basis=a, slip=s, cap=c, bcuts=v[1], bcagr=v[0]["cagr"], bdd=v[0]["dd"]) for (a, s, c), v in base.items()])
df = df.join(bc, on=["basis", "slip", "cap"]).with_columns((pl.col("bcuts") - pl.col("cuts")).alias("avoided"))
df = df.with_columns(((pl.col("dcagr") > 0) & (pl.col("ddd") > 0)).alias("dual"))
s = (df.group_by("sym", "m", "p", "k").agg(pl.col("dual").sum().alias("n_dual"), pl.col("dcagr").median().alias("med_dcagr"),
      pl.col("dcagr").min().alias("min_dcagr"), pl.col("ddd").median().alias("med_ddd"), pl.col("ddd").min().alias("min_ddd"),
      pl.col("drep").median().alias("med_drep"), pl.col("drep").min().alias("min_drep"), pl.col("dis").median().alias("med_dis"),
      pl.col("dis").min().alias("min_dis"), pl.col("prem_pct_yr").mean().alias("prem_yr"), pl.col("hedge_pnl_pct_yr").mean().alias("hpnl_yr"),
      pl.col("avoided").mean().alias("avoided"))
     .sort(["n_dual", "min_ddd"], descending=True))
s.write_csv("summary.csv")
pl.Config.set_tbl_rows(60)
print(s.with_columns(pl.col(pl.Float64).round(3)))
