"""G12：打磨后的候选档位 vs 现档，全套口径复核。

A′ = A + 周五 ts（VIX/VIX3M）< 1 才开；A″ = A′ + IWM 1 天流宽 4%（等张数，rf 按每张最大亏损中位数缩放）；
B′ = B + 所有周五流 ts < 1。平仓不变（IWM 持有到期，SPY 多天流止盈 30%）。
报：$25k 整数张 slip 0.5（主口径）、对手价、$100k / $1M、全交易日 Sharpe、分段、分年、跳空到期损益（真实中位结构，不合成净值）。
"""
from __future__ import annotations

import numpy as np
import polars as pl

from data import yf_daily
from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import STREAMS, TIERS, base_trades, report, simulate, stream_trades
from bt import stats

FRI = ("iwm_fri1", "spy_fri1_w", "spy_fri5")
CAL = pl.DataFrame({"date": yf_daily("SPY")["date"]})


def spec(tier_name, gate=False, w4=False):
    """返回 {name: (sym, wd, H, delta, width, tp, rf, gate)}。"""
    out = {}
    for n, rf in TIERS[tier_name].items():
        sym, wd, H, dl, w, tp = STREAMS[n]
        g = gate and n in FRI
        if w4 and n in ("iwm_fri1", "iwm_mon1"):
            ml_old = np.median([x.risk for x in stream_trades(sym, wd, H, dl, w)])
            ml_new = np.median([x.risk for x in stream_trades(sym, wd, H, dl, 0.04)])
            rf, w = rf * ml_new / ml_old, 0.04
        out[n] = (sym, wd, H, dl, w, tp, rf, g)
    return out


def build(sp, slip=0.5):
    streams = {}
    for n, (sym, wd, H, dl, w, tp, rf, g) in sp.items():
        rule = (lambda x: lambda s: s["gain"] >= x)(tp) if tp is not None else None
        streams[n] = (stream_trades(sym, wd, H, dl, w, rule, slip, ts_ok if g else None), rf)
    return streams


def sharpe_full(eq):
    e = CAL.filter((pl.col("date") >= eq["date"][0]) & (pl.col("date") <= eq["date"][-1])).join(eq, on="date", how="left")
    e = e.with_columns(pl.col("equity").forward_fill())
    return stats(e)["sharpe"]


def tails(sp):
    out = {}
    for leg, names in (("周末", ("iwm_fri1", "spy_fri1_w", "spy_fri5")), ("周一", ("iwm_mon1", "iwm_mon2"))):
        for g in (0.03, 0.047, 0.08):
            out[(leg, g)] = -sum(rf * gap_loss(med_struct(sym, wd, H, dl, w), g) for n, (sym, wd, H, dl, w, tp, rf, _) in sp.items()
                                 if n in names and sym == "IWM") - sum(
                rf * gap_loss(med_struct(sym, wd, H, dl, w), g) for n, (sym, wd, H, dl, w, tp, rf, _) in sp.items() if n in names and sym == "SPY")
    return out


def yearly(eq):
    y = eq.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").first(), pl.col("equity").last().alias("e1"))
    return " ".join(f"{r['y']} {r['e1'] / r['equity'] - 1:+.0%}" for r in y.iter_rows(named=True))


if __name__ == "__main__":
    cands = {"A": spec("A"), "A′（周五 ts<1）": spec("A", gate=True), "A″（A′ + IWM 1 天流宽 4%）": spec("A", gate=True, w4=True),
             "B": spec("B"), "B′（所有周五流 ts<1）": spec("B", gate=True)}
    for lab, sp in cands.items():
        eq, done = simulate(build(sp))
        r = report(eq)
        cp = report(simulate(build(sp, 1.0))[0])
        big = {k: report(simulate(build(sp), notional=k)[0]) for k in (100_000, 1_000_000)}
        t = tails(sp)
        print(f"\n== {lab}")
        print(f"   $25k：{r['cagr']:.1%} / {r['dd']:.1%}，Sharpe（全交易日）{sharpe_full(eq):.2f}，最差月 {r['worst_m']:.1%}，成交 {len(done)} 笔")
        print(f"   段：P0 {r['P0']:.0%} / DEV {r['DEV']:.0%} / REP {r['REP']:.0%}（REP 回撤 {r['REP_dd']:.1%}）；IS {r['IS']:.1%} / {r['IS_dd']:.1%}")
        print(f"   对手价 {cp['cagr']:.1%} / {cp['dd']:.1%}；$100k {big[100_000]['cagr']:.1%} / {big[100_000]['dd']:.1%}；$1M {big[1_000_000]['cagr']:.1%} / {big[1_000_000]['dd']:.1%}")
        print(f"   分年：{yearly(eq)}")
        print("   rf：" + "，".join(f"{n} {v[6]:.1%}{'（宽' + format(v[4], '.0%') + '）' if v[4] != STREAMS[n][4] else ''}" for n, v in sp.items()))
        print(f"   跳空到期损益（账户）：周末 −3% {t[('周末', 0.03)]:.0%} −4.7% {t[('周末', 0.047)]:.0%} −8% {t[('周末', 0.08)]:.0%} | "
              f"周一 −3% {t[('周一', 0.03)]:.0%} −4.7% {t[('周一', 0.047)]:.0%} −8% {t[('周一', 0.08)]:.0%}")
