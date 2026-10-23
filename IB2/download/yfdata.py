"""yfinance 日线 → data/extra 的 hive yf_daily（读写都经 hive.py）。yf 只留这一个数据集（用户 2026-10-23）：
分钟 / 小时线用富途 ohlc_1m，复权收盘用 yf_daily 的 adj 列。

  yf_daily(ticker)  → yf_daily/underlying=<T>/<T>.parquet（^ 换成 _）：OHLC（按拆股调整过）+ adj（复权收盘）+ volume，
                      全历史，12 小时内的缓存直接用
  daily(ticker)     只读、不联网：yf_daily 按 SPLITS 还原成当时的真实成交价（与期权行权价一致）

命令行：python download/yfdata.py SOXL ^VIX ...   （刷新这些标的的日线）
"""
from __future__ import annotations

import sys
import time
from datetime import date
from pathlib import Path

import polars as pl

import hive
from paths import EXTRA

# 标的拆股：(生效日, 比例)。yfinance 日线的 OHLC 已按拆股调整，生效日以前 × 比例（成交量 ÷ 比例）还原成当时的真实成交价。
# 2020-01 起对富途不复权 1 分钟线（ohlc_1m 16:00 收盘 ÷ yf_daily 收盘）逐个核出；2020 以前的拆股没有登记。
SPLITS = {"AAPL": ((date(2020, 8, 31), 4),), "AMZN": ((date(2022, 6, 6), 20),), "GOOGL": ((date(2022, 7, 18), 20),),
          "NVDA": ((date(2021, 7, 20), 4), (date(2024, 6, 10), 10)), "SMH": ((date(2023, 5, 5), 2),),
          "SOXL": ((date(2021, 3, 2), 15),), "SOXX": ((date(2024, 3, 7), 3),),
          "TSLA": ((date(2020, 8, 31), 5), (date(2022, 8, 25), 3)), "XLE": ((date(2025, 12, 5), 2),)}
_COLS = ["date", "open", "high", "low", "close", "adj", "volume"]


def _key(ticker: str) -> str:
    return ticker.replace('^', '_')


def yf_daily(ticker: str, start: str = "1990-01-01", root: Path = EXTRA) -> pl.DataFrame:
    """yfinance 日线（OHLC 按拆股调整、adj 复权收盘）。12 小时内的缓存直接用，否则整段重拉覆盖。"""
    k = _key(ticker)
    p = hive.path('yf_daily', k, f'{k}.parquet', root=root)
    if p.exists() and (time.time() - p.stat().st_mtime) < 12 * 3600:
        return hive.read('yf_daily', k, root=root)
    import yfinance as yf
    h = yf.Ticker(ticker).history(start=start, auto_adjust=False, actions=False)
    df = pl.from_pandas(h.reset_index()).select(
        pl.col("Date").dt.date().alias("date"), pl.col("Open").alias("open"), pl.col("High").alias("high"),
        pl.col("Low").alias("low"), pl.col("Close").alias("close"), pl.col("Adj Close").alias("adj"),
        pl.col("Volume").alias("volume"))
    hive.write(df, 'yf_daily', k, p.name, root=root)
    return df


def daily(ticker: str, root: Path = EXTRA, splits: dict = SPLITS) -> pl.DataFrame:
    """只读：yf_daily 还原拆股后的真实成交价（open / high / low / close × 比例，volume ÷ 比例；adj 不动）。
    没有文件抛 FileNotFoundError。"""
    k = _key(ticker)
    if not hive.files('yf_daily', k, root=root):
        raise FileNotFoundError(f'hive yf_daily 没有 {ticker}（python download/yfdata.py {ticker}）')
    df = hive.read('yf_daily', k, root=root).select(_COLS)
    f = pl.lit(1.0)
    for d, r in splits.get(ticker, ()):
        f = pl.when(pl.col("date") < d).then(f * r).otherwise(f)
    return df.with_columns(*(pl.col(c) * f for c in ("open", "high", "low", "close")), pl.col("volume") / f)


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit(__doc__)
    for t in sys.argv[1:]:
        d = yf_daily(t)
        print(t, d.height, d["date"].min(), d["date"].max())
