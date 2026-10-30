"""#97 记录 16：2022-01-03 → DATA_END 的年化（挂牌前用替身流 iwm_fri1，周五 → 周一；挂牌后照原档），$25k，IWMW 与 IWMWG60 各 c；
另报 c = 0.5 时逐年、逐流的笔数、权利金 / 宽度、胜率、每笔单位风险收益、大亏（亏 > 30% 风险）笔数。
在 IB2/ 下运行：python -B sellput/explore/i97/since2022.py > sellput/explore/i97/logs/since2022.log"""
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import polars as pl
from scripts import spec
from scripts.__main__ import load_market
from scripts.engine.backtest import backtest
from scripts.evaluate.metrics import summary
from scripts.plugin.weekday import WeekdaySpreads
from strategy.iwmw import VARIANTS
ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
CS = (0.2, 0.3, 0.4, 0.5)
class X(WeekdaySpreads):
    VARIANTS = {f"{b}|{c}": replace(VARIANTS[b], cap_c=c, alt=ALT) for b in ("IWMW", "IWMWG60") for c in CS}
m = load_market([X("IWMW|0.5")])
W = (date(2022, 1, 3), spec.DATA_END)
for k in X.VARIANTS:
    r = backtest(X(k), m, spec.CAPITAL, W)
    s = summary(r)
    e = r.equity.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").last())
    ys = e["equity"].to_list(); prev = [spec.CAPITAL] + ys[:-1]
    yr = " ".join(f"{y}:{a/b-1:+.0%}" for y, a, b in zip(e["y"].to_list(), ys, prev))
    print(f"{k} | {s['cagr']:.1%} / {s['maxdd']:.1%} / {s['calmar']:.1f} | 终值 ${ys[-1]:,.0f} | {yr}", flush=True)
pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(250)
for b in ("IWMW", "IWMWG60"):
    r = backtest(X(f"{b}|0.5"), m, spec.CAPITAL, "FULL")
    eq = dict(zip(r.equity["date"].to_list(), [float(r.capital)] + [float(x) for x in r.equity["equity"].to_list()[:-1]]))
    t = (r.trades.group_by("id", maintain_order=True).agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("qty").first(),
         pl.col("open_net").first(), pl.col("risk").first(), pl.col("pnl").sum())
         .with_columns(pl.col("opened").dt.date().alias("d0"), pl.col("opened").dt.year().alias("y")))
    t = t.with_columns(pl.col("d0").replace_strict(eq, default=None).alias("eq0"))
    t = t.with_columns((pl.col("pnl") / pl.col("eq0")).alias("c"), (pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("u"),
                       (-pl.col("open_net") / (-pl.col("open_net") + pl.col("risk") / 100)).alias("cw")).filter(pl.col("y") >= 2022)
    print(f"== {b} c = 0.5 逐年逐流")
    print(t.group_by("y", "tag").agg(pl.len().alias("n"), pl.col("cw").median().alias("权利金/宽度"), (pl.col("u") > 0).mean().alias("胜率"),
          pl.col("u").mean().alias("每笔u"), (pl.col("u") < -0.3).sum().alias("大亏"), pl.col("c").sum().alias("占权益合计")).sort("y", "tag"))
