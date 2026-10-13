"""#97 记录 18：每年 1 月 1 日 → 9 月 23 日（DATA_END 的月日）同一段的收益对比，看 2026 年到 9 月算不算正常。
同一条替身流净值（挂牌前周五 → 周一），IWMW / IWMWG60，c = 0.3 / 0.5；另报这段的周五单笔数、每笔单位风险收益、大亏（> 30% 风险）笔数、周一单合计。
在 IB2/ 下运行：python -B sellput/explore/i97/ytd.py > sellput/explore/i97/logs/ytd.log"""
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin.weekday import WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
FRI = ("iwm_fri2_d25_w2", "iwm_fri1_d25_w2")
END = (spec.DATA_END.month, spec.DATA_END.day)


class X(WeekdaySpreads):
    VARIANTS = {f"{b}|{c}": replace(VARIANTS[b], cap_c=c, alt=ALT) for b in ("IWMW", "IWMWG60") for c in (0.3, 0.5)}


m = load_market([X("IWMW|0.5")])
for k in X.VARIANTS:
    r = backtest(X(k), m, spec.CAPITAL, "FULL")
    e = r.equity
    eq = dict(zip(e["date"].to_list(), [float(r.capital)] + [float(x) for x in e["equity"].to_list()[:-1]]))
    t = (r.trades.group_by("id").agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("qty").first(), pl.col("risk").first(), pl.col("pnl").sum())
         .with_columns(pl.col("opened").dt.date().alias("d0")))
    t = t.with_columns((pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("u"),
                       pl.col("d0").replace_strict(eq, default=None).alias("eq0")).with_columns((pl.col("pnl") / pl.col("eq0")).alias("c"))
    print(f"## {k}")
    print("| 年 | 1/1 → 9/23 收益 | 折成年化 | 全年 | 周五单笔数 | 每笔 ÷ 风险 | 胜率 | 大亏 | 周五单占权益合计 | 周一单占权益合计 |")
    for y in range(2022, 2027):
        a, b = date(y, 1, 1), date(y, *END)
        p0 = e.filter(pl.col("date") < a)["equity"]
        e0 = float(p0[-1]) if p0.len() else float(r.capital)
        e1 = float(e.filter(pl.col("date") <= b)["equity"][-1])
        ye = e.filter(pl.col("date").dt.year() == y)["equity"]
        full = float(ye[-1]) / e0 - 1 if y < 2026 else float("nan")
        yt = e1 / e0 - 1
        ann = (1 + yt) ** (365.25 / (b - a).days) - 1
        w = t.filter((pl.col("d0") >= a) & (pl.col("d0") <= b))
        f, mo = w.filter(pl.col("tag").is_in(FRI)), w.filter(~pl.col("tag").is_in(FRI))
        print(f"| {y} | {yt:+.1%} | {ann:+.0%} | {'—' if y == 2026 else f'{full:+.0%}'} | {f.height} | {f['u'].mean():+.1%} | "
              f"{(f['u'] > 0).mean():.0%} | {(f['u'] < -0.3).sum()} | {f['c'].sum():+.0%} | {mo['c'].sum():+.0%} |")
