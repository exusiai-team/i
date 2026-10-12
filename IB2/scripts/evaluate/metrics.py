"""指标（标准约定，记录 7）：净值曲线前面补起始本金；年化以起始本金为基数、年数 = 覆盖的日历天数 / YEAR_DAYS；
最大回撤含起点；Sharpe = 逐日收益均值 / 标准差（ddof=1）× √ANN_DAYS，rf = 0。"""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np
import polars as pl

from scripts import spec


def curve(result) -> pl.DataFrame:
    eq = result.equity.select("date", "equity")
    start = eq["date"][0] - timedelta(days=1)
    return pl.concat([pl.DataFrame({"date": [start], "equity": [float(result.capital)]}), eq])


def summary(result) -> dict:
    eq = result.equity
    cap = float(result.capital)
    v = np.concatenate([[cap], eq["equity"].to_numpy()])
    r = v[1:] / v[:-1] - 1
    days = (eq["date"][-1] - eq["date"][0]).days + 1
    yrs = days / spec.YEAR_DAYS
    ret = v[-1] / cap - 1
    cagr = (v[-1] / cap) ** (1 / yrs) - 1 if v[-1] > 0 else -1.0
    dd = float(np.min(v / np.maximum.accumulate(v) - 1))
    sd = float(np.std(r, ddof=1)) if len(r) > 1 else 0.0
    m = monthly_returns(eq, cap)
    return dict(ret=float(ret), cagr=float(cagr), maxdd=dd, calmar=float(cagr / -dd) if dd < 0 else None,
                sharpe=float(np.mean(r) / sd * math.sqrt(spec.ANN_DAYS)) if sd > 0 else None,
                worst_day=float(np.min(r)), worst_month=float(m["ret"].min()) if m.height else None,
                n_days=len(r))


def _period(eq: pl.DataFrame, capital: float, key: pl.Expr, name: str) -> pl.DataFrame:
    last = eq.with_columns(key.alias(name)).group_by(name, maintain_order=True).agg(pl.col("equity").last())
    prev = last["equity"].shift(1).fill_null(capital)
    return last.with_columns((pl.col("equity") / prev - 1).alias("ret")).select(name, "ret")


def yearly_returns(eq: pl.DataFrame, capital: float) -> pl.DataFrame:
    return _period(eq, capital, pl.col("date").dt.year(), "year")


def monthly_returns(eq: pl.DataFrame, capital: float) -> pl.DataFrame:
    return _period(eq, capital, pl.col("date").dt.strftime("%Y-%m"), "month")


def weekly_returns(eq: pl.DataFrame, capital: float) -> pl.DataFrame:
    return _period(eq, capital, pl.col("date").dt.strftime("%G-%V"), "week")
