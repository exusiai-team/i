"""期权研究数据层：读 ThetaData 免费档期权 EOD 缓存（2023-06-01 起，17:15 ET 收盘盘口，call+put）+ yfinance 标的/指数日线。

免费档限制（2026-09-28 实测）：期权只有 EOD，无 greeks/OI/分钟；指数、股票历史受限 → 标的日线用 yfinance。
下载代码都在 IB2/download/（数据根 paths.py、ThetaData thetadl.py、yfinance yfdata.py），这里只读缓存、转引。
补期权缓存：python download/thetadl.py option-eod SYM:DTE ...（在 IB2 目录运行）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]                              # opt → explore → sellput → IB2
sys.path.insert(0, str(IB2 / "download"))
import hive  # noqa: E402,F401  数据读写只经 hive.py
from paths import DATA, ENV, EXTRA  # noqa: E402,F401
from thetadl import FIRST, TIER, et_today, load_cached  # noqa: E402,F401
from yfdata import yf_daily  # noqa: E402,F401
# books.py 加工后的链（可重建）。免费档（2023-06 起）用 _enriched；THETADATA_TIER=value 等读 2020 起的长 EOD，另放一处，两者不混用
ENRICHED = HERE / ("_enriched" if TIER == "free" else f"_enriched_{TIER}")


def load(sym: str, max_dte: int, start=None, end=None) -> pl.DataFrame:
    return load_cached("option-eod", sym, {"max_dte": max_dte}, start, end)
