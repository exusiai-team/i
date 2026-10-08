"""G21：现行档位（strategy.py）的稳定性与可回收项。
1. 按 ISO 周 block bootstrap 实际日收益（5000 次，种子 0）：年化与最大回撤的分布。只重排真实收益，不生成价格，也不含样本外的跳空。
2. 执行与现金：slip 0 / 0.25 / 0.5 / 1.0，以及 slip 0.5 加 T-bill 利息（books.cash_rate，IBKR 约基准 − 0.5%）。"""
from __future__ import annotations

import numpy as np
import polars as pl

from books import cash_rate
from bt import portfolio
from final import ENTRY, _sig, gen_trades
from g17_verify import run
from g_lib import fmt, report
from strategy import STREAMS, TIERS, backtest_spec, fomc_ok


def run_interest(tier, notional=25_000):
    trs = []
    for n, rf in TIERS[tier].items():
        s = STREAMS[n]; sp = backtest_spec(s); f = ENTRY[sp["entry"]]
        for x in gen_trades(sp["cfg"]):
            if x.t0 in _sig() and f(_sig()[x.t0]) and fomc_ok(s, x.t0, x.legs[0].exp):
                x.info = {"w": rf / 0.1, "stream": n}; trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, _ = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=cash_rate(), integer_notional=notional)
    return eq.with_columns(pl.col("equity") / notional)


def bootstrap(eq, n=5000, seed=0):
    rng = np.random.default_rng(seed)
    e = eq.with_columns(pl.col("date").dt.strftime("%G-%V").alias("wk"))
    v = e["equity"].to_numpy(); d = v[1:] / v[:-1] - 1
    blocks = {}
    for w, x in zip(e["wk"].to_list()[1:], d):
        blocks.setdefault(w, []).append(x)
    B = list(blocks.values()); k = len(B)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    cagr, mdd = [], []
    for _ in range(n):
        path = np.cumprod(1 + np.concatenate([B[i] for i in rng.integers(0, k, k)]))
        cagr.append(path[-1] ** (1 / yrs) - 1); mdd.append((path / np.maximum.accumulate(path) - 1).min())
    return np.array(cagr), np.array(mdd)


if __name__ == "__main__":
    for tier in TIERS:
        eq, _ = run(tier)
        c, m = bootstrap(eq)
        print(f"== {tier}：bootstrap 年化中位 {np.median(c):.0%}（5%–95% {np.quantile(c, .05):.0%} ~ {np.quantile(c, .95):.0%}），"
              f"最大回撤中位 {np.median(m):.1%}，95% 分位 {np.quantile(m, .05):.1%}，99% 分位 {np.quantile(m, .01):.1%}")
        for slip in (0.0, 0.25, 0.5, 1.0):
            print(f"   slip {slip:<4} {fmt(report(run(tier, slip)[0]))}")
        print(f"   slip 0.5 + 利息 {fmt(report(run_interest(tier)))}")
