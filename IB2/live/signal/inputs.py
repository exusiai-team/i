"""开仓前要的日线输入：休市日历、IWM n 日已实现波动、VIX / VIX3M、^IRX 利率，都截至前一交易日。
日线与回测同源（yfinance，经 download/yfdata.py；超过 12 小时自动重拉），休市日历用 ThetaData ref/calendar。
前一交易日的收盘不在日线里就拒绝（返回 None，信号层当作门槛不过），不拿更旧的值顶替。"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "download"))
import yfdata  # noqa: E402
from paths import EXTRA  # noqa: E402

from scripts.engine.market import SPLITS  # noqa: E402
from scripts.plugin.weekday import ANCHOR, rv_n  # noqa: E402


def holidays(*years: int) -> frozenset:
    """全天休市日（thetaref 写的 ref/calendar/calendar_<年>.parquet）；缺某年的文件就报错，不猜。"""
    out = set()
    for y in years:
        p = EXTRA / "ref" / "calendar" / f"calendar_{y}.parquet"
        if not p.exists():
            raise FileNotFoundError(f"缺 {p}（python download/thetaref.py --calendar）")
        d = pl.read_parquet(p).filter(pl.col("type") == "full_close")
        out |= {date.fromisoformat(x) for x in d["date"]}
    return frozenset(out)


def _upto(ticker: str, day: date) -> pl.DataFrame:
    yfdata.yf_daily(ticker)
    return yfdata.daily(ticker).filter(pl.col("date") <= day).sort("date")


def close_on(ticker: str, day: date) -> float | None:
    h = _upto(ticker, day)
    return float(h["close"][-1]) if h.height and h["date"][-1] == day else None


def gate_rv(n: int, day: date) -> float | None:
    """= WeekdaySpreads._gate_rv：IWM 截至 day（含）的 n 日已实现波动；day 的收盘不在就 None。"""
    h = _upto(ANCHOR, day).tail(n + 1)
    if not h.height or h["date"][-1] != day:
        return None
    return rv_n(h["date"].to_list(), h["close"].to_numpy(), n, SPLITS.get(ANCHOR, ()))


def rate(day: date) -> float:
    """= WeekdaySpreads._rate：day 及以前最后一个 ^IRX 收盘（年化）；没有就 0.04。"""
    h = _upto("^IRX", day)
    return float(h["close"][-1]) / 100 if h.height else 0.04
