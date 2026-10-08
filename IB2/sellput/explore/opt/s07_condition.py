"""S07：核心 SPX 价差的逐笔收益按入场状态分桶（IS / OOS 分开），看状态是否可用于调仓位。"""
import numpy as np, polars as pl
from books import book
from signals import spx_signals
from strat import IS_END, build
b = book("SPXW", 60)
sig = spx_signals()
rows = []
for name, spec, rule in [("put|30|0.1|0.04|tp50", {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.04)}, {"tp": 0.5}),
                         ("put|45|0.05|0.04|tp50t", {"dte": 45, "lo": 40, "hi": 50, "put": (0.05, 0.04)}, {"tp": 0.5, "exit_dte": 7})]:
    for t in b.dates:
        legs = build(b, t, spec); tr = b.open(t, legs) if legs else None
        if tr is None: continue
        x = b.run(tr, **rule)
        if x.exit == "open": continue
        rows.append({"cfg": name, "t0": t, "ret": x.total / x.risk, "credit_risk": -x.cost0 / x.risk, "otm": 1 - legs[0].strike / b.settle.get(t, np.nan)})
tr = pl.DataFrame(rows).join(sig.rename({"date": "t0"}), on="t0", how="left").with_columns(
    pl.when(pl.col("t0") <= IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")).alias("seg"))
tr.write_parquet("out/s07_trades.parquet")
def bucket(col, q=4):
    return tr.with_columns(pl.col(col).qcut(q, allow_duplicates=True).cast(pl.String).alias("b")).group_by("cfg", "b", "seg").agg(
        pl.len().alias("n"), pl.col("ret").mean().alias("mean"), pl.col("ret").quantile(0.05).alias("q05"), pl.col("credit_risk").mean().alias("cr")).sort("cfg", "b", "seg")
with pl.Config(tbl_rows=80, tbl_width_chars=200, float_precision=3):
    for col in ["vix", "ts", "ma200", "ret5", "vrp"]:
        print("===", col); print(bucket(col).filter(pl.col("cfg") == "put|30|0.1|0.04|tp50"))
