"""A10：S10 面板的格子统计。段按 sellput/README.md：P0 ≤2023-12 / DEV 2024-01→2025-09-24 / REP 2025-09-25→。"""
import sys, numpy as np, polars as pl
from datetime import date
sym = sys.argv[1]
d = pl.read_parquet(f"out/s10_{sym}.parquet").with_columns(
    pl.when(pl.col("t0") <= date(2023, 12, 31)).then(pl.lit("P0")).when(pl.col("t0") <= date(2025, 9, 24)).then(pl.lit("DEV")).otherwise(pl.lit("REP")).alias("seg"),
    (1 + 0.3 * pl.col("ror")).log().alias("g30"))
WD = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri"}
a = d.group_by("wd", "h", "delta", "width", "exit").agg(
    pl.len().alias("n"), pl.col("ror").mean().alias("ror"), (pl.col("ror").mean() / pl.col("ror").std() * pl.len().sqrt()).alias("t"),
    (pl.col("ror") > 0).mean().alias("win"), pl.col("ror").min().alias("worst"), pl.col("hold").mean().alias("hold"),
    *[pl.col("ror").filter(pl.col("seg") == s).mean().alias(f"r_{s}") for s in ("P0", "DEV", "REP")])
a = a.with_columns(pl.min_horizontal("r_P0", "r_DEV", "r_REP").alias("r_min"), (pl.col("ror") / pl.col("hold").clip(1, None)).alias("per_day"),
                   pl.col("wd").replace_strict(WD).alias("day"))
good = a.filter((pl.col("r_min") > 0) & (pl.col("t") > 2.5) & (pl.col("n") >= 80))
with pl.Config(tbl_rows=40, tbl_width_chars=250, float_precision=3):
    print(f"{sym}: 三段都为正且 t>2.5 的格子 {good.height}/{a.height}")
    print(good.sort("per_day", descending=True).select("day", "h", "delta", "width", "exit", "n", "ror", "t", "win", "worst", "hold", "per_day", "r_P0", "r_DEV", "r_REP").head(30))
    print("每个 (星期, h) 最好的格子数量：")
    print(good.group_by("day", "h").agg(pl.len(), pl.col("per_day").max()).sort("per_day", descending=True).head(15))
