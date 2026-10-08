import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import json, sys
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
t = sys.argv[1]
Y = json.load(open(HERE / f"e17_{t}_yearly.json"))
keys = [k for k in Y if k.split("|")[0] in ("none", "vrp>=0.15") and k.split("|")[1] in ("14", "21") and k.split("|")[2] == "0.7" and k.split("|")[3] in ("0.1", "CSP")]
bh = yf_close(t).with_columns(pl.col("date").dt.year().alias("y")).group_by("y").agg(pl.col("close").last()).sort("y").with_columns(pl.col("close").pct_change().alias("bh"))
tab = pl.DataFrame({"year": sorted({int(y) for k in keys for y in Y[k]})})
for k in keys:
    tab = tab.with_columns(pl.col("year").replace_strict({int(y): v for y, v in Y[k].items()}, default=None).alias(k))
tab = tab.join(bh.select(pl.col("y").alias("year"), "bh"), on="year", how="left")
print(tab)
