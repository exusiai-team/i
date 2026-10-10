"""稳健性亮点：去掉最好一笔 / 最好一周后的曲线、逐年对比、按流的集中度、向前滚动。
去掉最好一笔 = 从它了结那天起净值减去它的盈亏（不重算之后的定仓，是近似）。"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import polars as pl

from scripts import spec
from scripts.engine.backtest import backtest
from scripts.evaluate.metrics import summary, weekly_returns, yearly_returns


def without_best_trade(result):
    if result.trades.is_empty():
        return result
    best = result.trades.sort("pnl", descending=True).row(0, named=True)
    cut = best["closed"].date()
    eq = result.equity.with_columns(pl.when(pl.col("date") >= cut).then(pl.col("equity") - best["pnl"])
                                    .otherwise(pl.col("equity")).alias("equity"))
    return replace(result, equity=eq)


def without_best_week(result):
    """把收益最高的一周改成 0，按逐日收益重新连乘。"""
    eq = result.equity
    wk = eq["date"].dt.strftime("%G-%V")
    w = weekly_returns(eq, result.capital)
    best = w.sort("ret", descending=True)["week"][0]
    v = np.concatenate([[result.capital], eq["equity"].to_numpy()])
    r = v[1:] / v[:-1]
    r[(wk == best).to_numpy()] = 1.0
    return replace(result, equity=eq.with_columns(pl.Series("equity", result.capital * np.cumprod(r))))


def yearly_vs(a, b) -> dict:
    ya, yb = yearly_returns(a.equity, a.capital), yearly_returns(b.equity, b.capital)
    j = ya.join(yb, on="year", suffix="_b")
    return dict(years=j.height, not_worse=int((j["ret"] >= j["ret_b"] - 1e-12).sum()),
                table=j.rename({"ret": "new", "ret_b": "base"}))


def concentration(result) -> dict:
    t = result.trades
    if t.is_empty():
        return dict(top=None, top_share=None)
    g = t.group_by("tag").agg(pl.col("pnl").sum()).sort("pnl", descending=True)
    tot = float(g["pnl"].clip(lower_bound=0).sum())
    return dict(top=g["tag"][0], top_share=float(g["pnl"][0]) / tot if tot > 0 else None,
                by_tag={k: float(v) for k, v in g.iter_rows()})


def walk_forward(strategy, market, capital: float = spec.CAPITAL) -> dict | None:
    """策略有 select(train_window) 时：每折在训练段选参，检验段从 capital 起跑，检验段收益连乘；没有 select → None。"""
    if not hasattr(strategy, "select"):
        return None
    out = {}
    for name, (train, test) in spec.FOLDS.items():
        r = backtest(strategy.select(train), market, capital, test)
        out[name] = summary(r)
    out["chain"] = float(np.prod([1 + s["ret"] for s in out.values()]))
    return out
