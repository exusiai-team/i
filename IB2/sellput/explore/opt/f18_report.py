"""F18：定稿档位 A/B 的报告：月度收益、各流贡献、各流单独表现（整数张 $25k、无利息、slip 0.5）。"""
import numpy as np, polars as pl
from bt import portfolio, stats
from final import gen_trades, ENTRY, _sig, summary, monthly
from f09_greedy import SEG
from strategy import STREAMS, TIERS, backtest_spec, fomc_ok
def trades(n):
    sp = backtest_spec(STREAMS[n]); f = ENTRY[sp["entry"]]
    return [x for x in gen_trades(sp["cfg"]) if x.t0 in _sig() and f(_sig()[x.t0]) and fomc_ok(STREAMS[n], x.t0, x.legs[0].exp)]
for tier, w in TIERS.items():
    trs = []
    for n, rf in w.items():
        for x in trades(n):
            x.info = {"w": rf / 0.1, "stream": n}; trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=25_000)
    eq = eq.with_columns(pl.col("equity") / 25_000)
    eq.write_parquet(f"out/final_{tier}.parquet")
    s = summary(eq); seg = {k: stats(eq, a, z).get("cagr", float("nan")) for k, a, z in SEG}
    print(f"\n===== 档位 {tier}：CAGR {s['all_cagr']:.1%} 最大回撤 {s['all_maxdd']:.1%} Sharpe {s['all_sharpe']:.2f} 月胜率 {s['all_pos_m']:.0%} 最差月 {s['all_worst_m']:.1%} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%}")
    m = monthly(eq)
    with pl.Config(tbl_width_chars=200, float_precision=3, tbl_rows=10):
        print(m.select("y", *[c for c in [str(i) for i in range(1, 13)] if c in m.columns]))
    rs = [c for c in eq.columns if c.startswith("r_")]
    print("各流累计收益贡献（日收益之和）：", {c[2:]: round(float(eq[c].sum()), 3) for c in rs})
    print("各流笔数 / 胜率：", {n: (sum(1 for x, u in done if x.info["stream"] == n and u > 0),
                                 round(float(np.mean([x.total > 0 for x, u in done if x.info["stream"] == n and u > 0] or [np.nan])), 2)) for n in w})
    yr = eq.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").first(), pl.col("equity").last().alias("e1"))
    print("分年：", {r["y"]: f"{r['e1'] / r['equity'] - 1:+.0%}" for r in yr.iter_rows(named=True)})
