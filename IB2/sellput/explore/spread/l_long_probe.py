"""l_long.py 的前置核对：SOXL 2020-10 起的 put 链覆盖、拆股日、yfinance 收盘（拆股复权）与期权隐含现价是否对得上。只读，离线。
用法（在 IB2 下）：THETADATA_TIER=value PYTHONUTF8=1 ../.venv/Scripts/python.exe -B sellput/explore/spread/l_long_probe.py > sellput/explore/spread/l_long_probe.log 2>&1; echo "EXIT_CODE=$?" >> sellput/explore/spread/l_long_probe.log
"""
import os; os.environ["THETADATA_TIER"] = "value"
import sys, time; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _base import *
import thetadl
from thetadl import load_range
from _yf import yfraw
print("FIRST", thetadl.FIRST, "SLOTS", thetadl.SLOTS, flush=True)

t0 = time.time()
puts = load_range("put-eod", "SOXL", date(2020, 10, 1), date(2026, 9, 24), {"max_dte": 45}, cache=CACHE, download=False)
print("rows", puts.height, "load s", round(time.time() - t0, 1), puts.columns, flush=True)
puts = puts.unique(["date", "expiration", "strike"]).sort("date", "expiration", "strike")
print("unique rows", puts.height, "date range", puts["date"].min(), puts["date"].max(), "days", puts["date"].n_unique())

# 每日的期权覆盖：交易日数 / 每月日数
m = puts.group_by(pl.col("date").dt.strftime("%Y-%m").alias("ym")).agg(pl.col("date").n_unique().alias("days"), pl.len().alias("rows"),
                                                                   pl.col("strike").median().alias("k_med")).sort("ym")
print(m)

# 隐含现价下界：put 中间价 ≥ K − S → S ≥ K − mid；深度价内、短期的 put 近似取等
q = puts.with_columns(((pl.col("bid") + pl.col("ask")) / 2).alias("mid"), (pl.col("expiration") - pl.col("date")).dt.total_days().alias("dte")).filter(
    (pl.col("bid") > 0) & (pl.col("dte") <= 10))
imp = q.with_columns((pl.col("strike") - pl.col("mid")).alias("s_lb")).group_by("date").agg(pl.col("s_lb").max().alias("s_lb")).sort("date")
SPLIT = date(2021, 3, 2)
yf = yfraw("SOXL").select("date", (pl.col("close") * pl.when(pl.col("date") < SPLIT).then(15).otherwise(1)).alias("yf"), pl.col("close").alias("yf_raw"))
j = imp.join(yf, on="date", how="inner").with_columns((pl.col("s_lb") / pl.col("yf")).alias("ratio"))
print("around split (s_lb = max(K - mid) over dte<=10; yf = split-undone close)")
print(j.filter(pl.col("date").is_between(date(2021, 2, 19), date(2021, 3, 10))))
print(j.group_by(pl.col("date").dt.year().alias("y")).agg(pl.col("ratio").median().alias("med"), pl.col("ratio").min().alias("lo"),
                                                         pl.col("ratio").max().alias("hi"), pl.len().alias("n")).sort("y"))
print("days with ratio > 1.05 or < 0.8:", j.filter((pl.col("ratio") > 1.05) | (pl.col("ratio") < 0.8)).height, "of", j.height)
print(j.filter((pl.col("ratio") > 1.05) | (pl.col("ratio") < 0.8)).head(40))
