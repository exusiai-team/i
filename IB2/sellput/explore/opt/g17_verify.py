"""G17：按 strategy.py 现行定义（周五 ts < 1、多天流避开 FOMC、档位倍数 SCALE）复核 A / A4 / B 的全套口径。
与 f18_report 同一条路径（backtest_spec → final.gen_trades → bt.portfolio），另加对手价、$100k / $1M、全交易日 Sharpe。"""
from __future__ import annotations

import polars as pl

from bt import portfolio, stats
from data import yf_daily
from final import ENTRY, _sig, gen_trades
from g_lib import report
from strategy import STREAMS, TIERS, backtest_spec, fomc_ok

CAL = pl.DataFrame({"date": yf_daily("SPY")["date"]})


def run(tier, slip=0.5, notional=25_000):
    trs = []
    for n, rf in TIERS[tier].items():
        s = STREAMS[n]; sp = backtest_spec(s); f = ENTRY[sp["entry"]]
        for x in gen_trades(sp["cfg"], slip):
            if x.t0 in _sig() and f(_sig()[x.t0]) and fomc_ok(s, x.t0, x.legs[0].exp):
                x.info = {"w": rf / 0.1, "stream": n}
                trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=notional)
    return eq.with_columns(pl.col("equity") / notional), done


def sharpe_full(eq):
    e = CAL.filter((pl.col("date") >= eq["date"][0]) & (pl.col("date") <= eq["date"][-1])).join(eq, on="date", how="left")
    return stats(e.with_columns(pl.col("equity").forward_fill()))["sharpe"]


if __name__ == "__main__":
    for tier in TIERS:
        eq, done = run(tier)
        r = report(eq)
        cp = report(run(tier, 1.0)[0])
        big = {k: report(run(tier, notional=k)[0]) for k in (100_000, 1_000_000)}
        y = eq.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(
            pl.col("equity").first(), pl.col("equity").last().alias("e1"))
        m = stats(eq)
        print(f"== {tier}：$25k {r['cagr']:.1%} / {r['dd']:.1%}，Sharpe（全交易日）{sharpe_full(eq):.2f}，月胜率 {m['pos_m']:.0%}，最差月 {r['worst_m']:.1%}，{len(done)} 笔")
        print(f"   P0 {r['P0']:.0%} / DEV {r['DEV']:.0%} / REP {r['REP']:.0%}（REP 回撤 {r['REP_dd']:.1%}）；IS {r['IS']:.1%} / {r['IS_dd']:.1%}")
        print(f"   对手价 {cp['cagr']:.1%} / {cp['dd']:.1%}；$100k {big[100_000]['cagr']:.1%} / {big[100_000]['dd']:.1%}；$1M {big[1_000_000]['cagr']:.1%} / {big[1_000_000]['dd']:.1%}")
        print("   分年：" + " ".join(f"{a['y']} {a['e1'] / a['equity'] - 1:+.0%}" for a in y.iter_rows(named=True)))
