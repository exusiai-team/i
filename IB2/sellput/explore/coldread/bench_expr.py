"""研究视图里逐行表达式各自的耗时（一个月原始文件、流式引擎）。用法：python -B bench_expr.py <原始 parquet>"""
import sys
import time

import polars as pl

f = sys.argv[1]
lf = pl.scan_parquet(f)
print(lf.collect_schema())


def t(label, *exprs, n=3):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        out = lf.select(*exprs).collect(engine="streaming")
        best = min(best, time.perf_counter() - t0)
    print(f"{label:45s} {best:6.3f}s")
    return out


ts = pl.col("timestamp")
t("timestamp", ts)
t("convert_tz(NY)", ts.dt.convert_time_zone("America/New_York"))
t("replace_tz(None)", ts.dt.replace_time_zone(None))
ny = ts.dt.convert_time_zone("America/New_York").dt.replace_time_zone(None)
t("ny date+time", ny.dt.date().alias("d"), ny.dt.time().alias("t"))
t("tz date (tz-aware)", ts.dt.date())
t("expiration raw", pl.col("expiration"))
t("expiration to_date fmt", pl.col("expiration").str.to_date("%Y-%m-%d"))
t("expiration cast Categorical", pl.col("expiration").cast(pl.Categorical))
t("right raw", pl.col("right"))
t("right slice", pl.col("right").str.slice(0, 1))
t("right == 'PUT'", pl.col("right") == "PUT")
t("strike bid ask", "strike", "bid", "ask")
