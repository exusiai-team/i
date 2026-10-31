"""专题二 第二轮 #1、#11、#12（只研究）。
#1  周四 13:30 开、同一个周二到期（iwm_thu3_d25_w2：Δ0.25 宽 2%），替代 / 加在周五流前面，经引擎：
      THU  = IWMWG60 把周五流换成周四流（周四只查现行门槛：VIX ≤ 30、FOMC；RV60 门槛只管周五）
      THU+ = 周四流 + 周五流都开（同一份尾部预算，周四先占）
    市价单、限价单两版。
#11 / #12 跨周（哪个周末开）：panel2 的 13:30 市价单（不设门槛，2021-10 起），按 月末最后一个周五 / 季末 / OPEX 周 / 周四收盘在 20 日线之上与否 分组，
    报每笔均值与对其余的 Welch t。
在 IB2/ 下运行：python -B sellput/explore/timing/round2b.py"""
import math
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))

from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin.weekday import STREAMS, Stream  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402
from full import seg  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
THU, FRI = "iwm_thu3_d25_w2", "iwm_fri2_d25_w2"
STREAMS[THU] = Stream(THU, "IWM", 3, 3, 0.25, 0.02, None, 3.0)


def p1():
    base = IWMW.VARIANTS["IWMWG60"]
    w = dict(base.weights)
    tiers = {"BASE": base,
             "THU": replace(base, weights={(THU if n == FRI else n): x for n, x in w.items()}),
             "THU+": replace(base, weights={THU: w[FRI], **w})}
    for mkt in (False, True):
        for name, t in tiers.items():
            t = replace(t, entry=None) if mkt else t
            st = type("T", (IWMW,), {"VARIANTS": {name: t}})(name)
            res = backtest(st, load_market([st]), spec.CAPITAL, (spec.S0, spec.DATA_END))
            f, o = seg(res.equity, spec.S0, spec.DATA_END), seg(res.equity, *spec.OOS)
            tr = res.trades.with_columns((pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("r"))
            per = tr.group_by(pl.col("tag").str.slice(4, 4)).agg(pl.len(), pl.col("r").mean().round(4), pl.col("pnl").sum().round(0))
            print(f"#1 {'市价' if mkt else '限价'} {name:5s} FULL {f['cagr']:.1%} / {f['mdd']:.1%} / {f['calmar']:.2f}  OOS {o['cagr']:.1%} / {o['mdd']:.1%}  "
                  f"{per.sort('tag').to_dicts()}")


def p11():
    x = pl.read_parquet(OUT / "p2_1330.parquet").select("d", "ret")
    px = daily("IWM").select("date", "close").sort("date").with_columns(pl.col("close").rolling_mean(20).alias("ma20"))
    thu = px.with_columns(pl.col("date").shift(-1).alias("next")).select(pl.col("next").alias("d"), (pl.col("close") > pl.col("ma20")).alias("above"))
    x = x.join(thu, on="d", how="left")
    fr = x["d"].to_list()
    last_fri = {d for d in fr if (d.month != (d.replace(day=28)).month) or all(o.month != d.month or o <= d for o in fr if o > d and (o - d).days <= 7)}
    x = x.with_columns(pl.col("d").is_in(list(last_fri)).alias("month_end"),
                       (pl.col("d").is_in(list(last_fri)) & pl.col("d").dt.month().is_in([3, 6, 9, 12])).alias("qtr_end"),
                       ((pl.col("d").dt.day() >= 15) & (pl.col("d").dt.day() <= 21)).alias("opex"))
    print(f"\n#11/#12 哪个周末开（{x.height} 个周五，13:30 市价、不设门槛；均值 = 每笔 ret）")
    for c in ("month_end", "qtr_end", "opex", "above"):
        a, b = x.filter(pl.col(c) == True)["ret"].to_numpy(), x.filter(pl.col(c) == False)["ret"].to_numpy()  # noqa: E712
        se = math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
        print(f"   {c:9s} 是 n {len(a):3d} 均值 {a.mean():+.4f} 最差 {a.min():+.3f} | 否 n {len(b):3d} 均值 {b.mean():+.4f} 最差 {b.min():+.3f} | 差 t {(a.mean() - b.mean()) / se:+.2f}")


FRI15 = "iwm_fri2_d15_w2"
STREAMS[FRI15] = Stream(FRI15, "IWM", 4, 2, 0.15, 0.02, None, 3.0)


def p9():
    """#9 按盘中状态换行权价：13:30 离日内高点回撤 ≥ 1σ（features.parquet 的 dd_hi）就卖 Δ0.15，否则 Δ0.25；周一流不动。"""
    f = pl.read_parquet(OUT / "features.parquet").filter(pl.col("t") == "1330")
    far = set(f.filter(pl.col("dd_hi") <= -1.0)["d"].to_list())
    base = IWMW.VARIANTS["IWMWG60"]

    class Switch(IWMW):
        VARIANTS = {"SW": replace(base, weights={FRI: base.weights[FRI], FRI15: base.weights[FRI], **base.weights})}

        def on_time(self, bt):
            t = bt.now.date()
            keep = self.streams
            self.streams = [s for s in keep if not ((s.name == FRI and t in far) or (s.name == FRI15 and t not in far))]
            try:
                super().on_time(bt)
            finally:
                self.streams = keep
    print(f"\n#9 回撤 ≥ 1σ 的周五 {len(far)} 个改卖 Δ0.15")
    for mkt in (False, True):
        t = replace(Switch.VARIANTS["SW"], entry=None) if mkt else Switch.VARIANTS["SW"]
        st = type("S", (Switch,), {"VARIANTS": {"SW": t}})("SW")
        res = backtest(st, load_market([st]), spec.CAPITAL, (spec.S0, spec.DATA_END))
        fu, o = seg(res.equity, spec.S0, spec.DATA_END), seg(res.equity, *spec.OOS)
        print(f"   {'市价' if mkt else '限价'} FULL {fu['cagr']:.1%} / {fu['mdd']:.1%} / {fu['calmar']:.2f}  OOS {o['cagr']:.1%} / {o['mdd']:.1%}  "
              f"Δ0.15 成交 {res.trades.filter(pl.col('tag') == FRI15).height} 笔、损益 {res.trades.filter(pl.col('tag') == FRI15)['pnl'].sum():+.0f}")


if __name__ == "__main__":
    if sys.argv[1:] == ["p9"]:
        p9()
    else:
        p11()
        p1()
        p9()
