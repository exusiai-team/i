"""等比例分摊 / 效率排序的缩放族对 B3 的双优检验（12 条件）。写 out/alloc_scaled.csv。"""
import numpy as np, polars as pl
import tilt as T
from tilt import SK, S, tail, IS_END
env = SK.Env(); caps = S.TAIL_CAP["B3"]
ret = {}
for x in env.trades("readme", 0.5):
    if x.t0 <= IS_END: ret.setdefault(x.info["stream"], []).append(float(np.sum(x.pnl)) / x.risk)
rank = {n: -np.mean(v) for n, v in ret.items()}
rows = []
for basis in SK.BASES:
    for slip in (0.5, 1.0):
        for cap in (25_000, 100_000, 1_000_000):
            b3 = env.metrics(env.run(basis, slip, cap, 1.14, caps)[0])
            for name, k in [("prorata", 1.0), ("prorata", 1.04), ("prorata", 1.08), ("order_eff", 1.02), ("order_eff", 1.04)]:
                tr = env.trades(basis, slip, k)
                if name == "prorata":
                    eq = T.prorata_portfolio(tr, env.cal, cap, env.spot, env.sym, SK.TAIL_SCEN, caps)
                else:
                    eq = tail.portfolio_tail(sorted(tr, key=lambda x: (x.t0, rank[x.info["stream"]])), env.cal, 0.1, cap,
                                             env.spot, env.sym, SK.TAIL_SCEN, caps)[0].with_columns(pl.col("equity") / cap)
                m = env.metrics(eq)
                rows.append(dict(cand=f"{name}_k{k}", basis=basis, slip=slip, capital=cap, dcagr=(m["cagr"]-b3["cagr"])*100,
                                 ddd=(m["dd"]-b3["dd"])*100, dREP=(m["REP"]-b3["REP"])*100, dual=m["cagr"]>b3["cagr"] and m["dd"]>b3["dd"]))
d = pl.DataFrame(rows); d.write_csv("out/alloc_scaled.csv")
print(d.group_by("cand").agg(pl.col("dual").sum().alias("n_dual"), pl.col("dcagr").median().round(1), pl.col("ddd").median().round(2),
      pl.col("ddd").min().round(2).alias("min_ddd"), pl.col("dREP").median().round(0)).sort("cand"))
