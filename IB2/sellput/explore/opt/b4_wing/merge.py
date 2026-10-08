"""B3 框架下把 8% 宽 IWM 流的预算并入 4% 宽流（同一最大亏损预算），配合 k 扫描；对 B3 的 12 条件双优。"""
import sys
from dataclasses import replace
import polars as pl
sys.path.insert(0, "../b3"); sys.path.insert(0, "..")
import select_k as SK, strategy as S, tail
env = SK.Env(); caps = S.TAIL_CAP["B3"]
W = S.TIERS["B2"]
MERGE = {"fri": ("iwm_fri1", "iwm_fri1_w4"), "mon": ("iwm_mon1", "iwm_mon1_w4")}
def variant(trs, which):
    drop = {MERGE[w][0] for w in which}; boost = {MERGE[w][1]: (W[MERGE[w][0]] + W[MERGE[w][1]]) / W[MERGE[w][1]] for w in which}
    return [replace(x, info={**x.info, "w": x.info["w"] * boost.get(x.info["stream"], 1.0)}) for x in trs if x.info["stream"] not in drop]
rows = []
for basis in SK.BASES:
    for slip in (0.5, 1.0):
        for cap in (25_000, 100_000, 1_000_000):
            b3 = env.metrics(env.run(basis, slip, cap, 1.14, caps)[0])
            for which in (("fri",), ("mon",), ("fri", "mon")):
                for k in (1.14, 1.2, 1.26, 1.32):
                    tr = variant(env.trades(basis, slip, k), which)
                    eq = tail.portfolio_tail(tr, env.cal, 0.1, cap, env.spot, env.sym, S.TAIL_SCEN, caps)[0].with_columns(pl.col("equity") / cap)
                    m = env.metrics(eq)
                    rows.append(dict(cand="+".join(which) + f"_k{k}", basis=basis, slip=slip, capital=cap,
                                     dcagr=(m["cagr"]-b3["cagr"])*100, ddd=(m["dd"]-b3["dd"])*100, dREP=(m["REP"]-b3["REP"])*100,
                                     dIS=(m["IS"]-b3["IS"])*100, dual=m["cagr"] > b3["cagr"] and m["dd"] > b3["dd"]))
d = pl.DataFrame(rows); d.write_csv("merge.csv")
pl.Config.set_tbl_rows(30)
print(d.group_by("cand").agg(pl.col("dual").sum().alias("n_dual"), pl.col("dcagr").median().round(1).alias("med_dcagr"), pl.col("dcagr").min().round(1).alias("min_dcagr"),
      pl.col("ddd").median().round(2).alias("med_ddd"), pl.col("ddd").min().round(2).alias("min_ddd"), pl.col("dREP").median().round(0).alias("dREP"), pl.col("dIS").median().round(0).alias("dIS")).sort("cand"))
