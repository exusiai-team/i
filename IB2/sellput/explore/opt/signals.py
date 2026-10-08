"""择时特征：全部来自真实日线（yfinance 指数/VIX 族），在 t 日收盘可得。"""
from __future__ import annotations

import numpy as np
import polars as pl

from data import yf_daily


def spx_signals() -> pl.DataFrame:
    def c(t, name):
        return yf_daily(t).select("date", pl.col("close").alias(name))
    d = (c("^GSPC", "spx").join(c("^VIX", "vix"), on="date", how="left").join(c("^VIX3M", "vix3m"), on="date", how="left")
         .join(c("^VIX9D", "vix9d"), on="date", how="left").join(c("^VVIX", "vvix"), on="date", how="left").sort("date")
         .with_columns(pl.col("vix", "vix3m", "vix9d", "vvix").fill_null(strategy="forward")))
    lr = pl.col("spx").log().diff()
    return d.with_columns(
        (pl.col("vix") / pl.col("vix3m")).alias("ts"),
        (pl.col("vix9d") / pl.col("vix")).alias("ts9"),
        (lr.rolling_std(10) * np.sqrt(252) * 100).alias("rv10"),
        (lr.rolling_std(20) * np.sqrt(252) * 100).alias("rv20"),
        (pl.col("spx") / pl.col("spx").rolling_mean(200) - 1).alias("ma200"),
        (pl.col("spx") / pl.col("spx").rolling_mean(50) - 1).alias("ma50"),
        (pl.col("spx") / pl.col("spx").rolling_mean(20) - 1).alias("ma20"),
        (pl.col("spx") / pl.col("spx").shift(1) - 1).alias("ret1"),
        (pl.col("spx") / pl.col("spx").shift(5) - 1).alias("ret5"),
        (pl.col("spx") / pl.col("spx").rolling_max(252) - 1).alias("dd252"),
    ).with_columns((pl.col("vix") - pl.col("rv20")).alias("vrp"))
