"""#121 第4轮 H6 深挖④：GEX 的符号惯例（客户买 put、卖 call → 做市商空 put、多 call）在 IWM 上对不对？用 EOD 数据粗核。
主动方：最后一笔成交在收盘前 15 分钟内的合约，z = (close − 中间价) / 半个价差（> 0 = 买方主动，< 0 = 卖方主动），截到 [−1, 1]；
开仓：次日 06:30 的 OI − 当天 06:30 的 OI > 0（当天净开仓）。客户开仓买入 → 做市商空这张 → 对做市商是负 gamma。
按 put / call × 价值状态（ln(K / F) 的 σ 单位：深虚 < −1.5、虚 −1.5…−0.3、平 ±0.3、实 > 0.3，call 取反号）分组，报成交量加权的平均 z，
以及只看净开仓日的 z。2024-04 起（IWM 周二到期挂牌后），到期 ≤ 45 天。在 IB2/ 下运行：uv run python -B sellput/explore/gex/sign.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2  # noqa: E402

sys.path.insert(0, str(IB2 / "download"))
import hive  # noqa: E402
from yfdata import daily  # noqa: E402

A, B = date(2024, 4, 19), date(2026, 9, 23)
eod = (hive.scan("option_eod", "IWM", A, B)
       .select(pl.col("created").dt.date().alias("d"), pl.col("expiration").str.to_date().alias("exp"), "strike",
               (pl.col("right").str.slice(0, 1) == "P").alias("put"), "close", "bid", "ask", "volume",
               (pl.col("last_trade").dt.hour().cast(pl.Int32) * 60 + pl.col("last_trade").dt.minute()).alias("lt"))
       .filter((pl.col("d") >= A) & (pl.col("d") <= B) & ((pl.col("exp") - pl.col("d")).dt.total_days() <= 45)
               & (pl.col("volume") > 0) & (pl.col("bid") > 0) & (pl.col("ask") > pl.col("bid")))
       .collect())
oi = (hive.scan("option_oi", "IWM", A, B)
      .select(pl.col("timestamp").dt.date().alias("d"), pl.col("expiration").str.to_date().alias("exp"), "strike",
              (pl.col("right").str.slice(0, 1) == "P").alias("put"), pl.col("open_interest").alias("oi"))
      .filter((pl.col("d") >= A) & (pl.col("d") <= B)).collect())
cal = sorted(oi["d"].unique().to_list())
nxt = pl.DataFrame({"d": cal[:-1], "d1": cal[1:]})
oi1 = oi.rename({"d": "d1", "oi": "oi1"})
x = (eod.join(nxt, on="d").join(oi, on=["d", "exp", "strike", "put"], how="left").join(oi1, on=["d1", "exp", "strike", "put"], how="left")
     .with_columns((pl.col("oi1") - pl.col("oi")).alias("doi")))
px = daily("IWM").select(pl.col("date").alias("d"), "close").sort("d")
px = px.with_columns((pl.col("close").log().diff().rolling_std(20) * math.sqrt(252)).alias("rv")).rename({"close": "S"})
x = x.join(px, on="d", how="left").drop_nulls(["S", "rv"])
T = ((pl.col("exp") - pl.col("d")).dt.total_days() + 0.5) / 365
x = x.with_columns(((pl.col("strike") / pl.col("S")).log() / (pl.col("rv") * T.sqrt())).alias("m"))
x = x.with_columns(pl.when(pl.col("put")).then(pl.col("m")).otherwise(-pl.col("m")).alias("otm"),
                   (((pl.col("close") - (pl.col("bid") + pl.col("ask")) / 2) / ((pl.col("ask") - pl.col("bid")) / 2)).clip(-1, 1)).alias("z"))
x = x.with_columns(pl.when(pl.col("otm") < -1.5).then(pl.lit("1 深虚")).when(pl.col("otm") < -0.3).then(pl.lit("2 虚"))
                   .when(pl.col("otm") <= 0.3).then(pl.lit("3 平")).otherwise(pl.lit("4 实")).alias("档"))
late = x.filter(pl.col("lt") >= 945)
print(f"{x['d'].n_unique()} 天，{x.height} 条合约日；最后成交在 15:45 后的 {late.height} 条（成交量占 {late['volume'].sum() / x['volume'].sum():.0%}）")
w = lambda c: ((pl.col(c) * pl.col("volume")).sum() / pl.col("volume").sum()).round(3)  # noqa: E731
print(late.group_by(pl.when(pl.col("put")).then(pl.lit("put")).otherwise(pl.lit("call")).alias("类"), "档")
      .agg(pl.col("volume").sum().alias("量"), w("z").alias("z 全部"),
           ((pl.col("z") * pl.col("volume")).filter(pl.col("doi") > 0).sum() / pl.col("volume").filter(pl.col("doi") > 0).sum()).round(3).alias("z 净开仓日"),
           ((pl.col("z") * pl.col("volume")).filter(pl.col("doi") < 0).sum() / pl.col("volume").filter(pl.col("doi") < 0).sum()).round(3).alias("z 净平仓日"))
      .sort("类", "档").to_pandas().to_string(index=False))
# 隐含的做市商 gamma 符号：净开仓日 z > 0 → 客户买开 → 做市商空 → 记负
