"""G20：把 A 的周末 / 周一预算分给 IWM、SPY、QQQ（同一结构 0.20Δ / 宽 8%，同样的门槛），总预算不变。

回测：$25k / $1M 整数张，slip 0.5，周五 ts < 1、多天流避开 FOMC；拆分比例按 IS 选，REP 样本外（QQQ 数据只到 2026-04，REP 里 QQQ 缺 5 个月）。
尾部：2000 年以来每个真实周末（周五收盘 → 下周一收盘，VIX ≤ 30），把三个标的当周末的真实涨跌代入各自中位结构的到期损益公式，
得到"这个周末如果满仓在场会亏多少"——逐个事件报，不串成净值、不年化。
"""
from __future__ import annotations

import numpy as np
import polars as pl

from data import yf_daily
from g05_width import gap_loss, med_struct
from g08_richness import ts_ok
from g_lib import fmt, report, simulate, stream_trades
from strategy import STREAMS as S2, TIERS, fomc_ok

A = TIERS["A"]
SPLITS = {"IWM 100%（= A）": {"IWM": 1.0}, "IWM 2/3 + SPY 1/3": {"IWM": 2 / 3, "SPY": 1 / 3},
          "IWM 1/2 + SPY 1/2": {"IWM": 0.5, "SPY": 0.5}, "IWM 1/2 + SPY 1/4 + QQQ 1/4": {"IWM": 0.5, "SPY": 0.25, "QQQ": 0.25},
          "三者各 1/3": {"IWM": 1 / 3, "SPY": 1 / 3, "QQQ": 1 / 3}}


def book_for(split):
    st = {}
    for sym, sh in split.items():
        st[f"{sym}_fri1"] = (stream_trades(sym, 4, 1, 0.20, 0.08, None, 0.5, ts_ok), A["iwm_fri1"] * sh)
        st[f"{sym}_mon1"] = (stream_trades(sym, 0, 1, 0.20, 0.08, None, 0.5, None), A["iwm_mon1"] * sh)
    st["iwm_mon2"] = (stream_trades("IWM", 0, 2, 0.20, 0.02, None, 0.5, lambda t0, p: fomc_ok(S2["iwm_mon2"], t0, p["E"])), A["iwm_mon2"])
    st["spy_thu6"] = (stream_trades("SPY", 3, 6, 0.30, 0.02, lambda s: s["gain"] >= 0.3, 0.5,
                                    lambda t0, p: fomc_ok(S2["spy_thu6"], t0, p["E"])), A["spy_thu6"])
    return st


def weekend_moves():
    px = None
    for sym in ("IWM", "SPY", "QQQ", "^VIX"):
        d = yf_daily(sym).select("date", pl.col("close").alias(sym))
        px = d if px is None else px.join(d, on="date", how="inner")
    px = px.sort("date").filter(pl.col("date") >= pl.date(2000, 6, 1))
    nxt = px.shift(-1)
    gap = (nxt["date"] - px["date"]).dt.total_days()
    ev = px.with_columns(gap.alias("gap"), *[(nxt[s] / px[s] - 1).alias(f"r_{s}") for s in ("IWM", "SPY", "QQQ")])
    return ev.filter((pl.col("date").dt.weekday() == 5) & (pl.col("gap") == 3) & (pl.col("^VIX") <= 30))


if __name__ == "__main__":
    ms = {s: med_struct(s, 4, 1, 0.20, 0.08) for s in ("IWM", "SPY", "QQQ")}
    wk = weekend_moves()
    print(f"真实周末（2000-06 起，VIX ≤ 30）：{wk.height} 个")
    for label, split in SPLITS.items():
        st = book_for(split)
        r25, r1m = report(simulate(st)[0]), report(simulate(st, 1_000_000)[0])
        loss = np.array([-sum(A["iwm_fri1"] * sh * gap_loss(ms[s], max(-row[f"r_{s}"], 0.0)) for s, sh in split.items())
                         for row in wk.iter_rows(named=True)])
        worst = np.sort(loss)[:5]
        print(f"\n== {label}")
        print(f"   $25k {fmt(r25)}")
        print(f"   $1M  {fmt(r1m)}")
        print(f"   历史真实周末套公式（仅周五流满仓）：最差 5 个 {', '.join(f'{x:.0%}' for x in worst)}；"
              f"亏 > 10% 的周末 {int((loss < -0.10).sum())} 个，> 20% 的 {int((loss < -0.20).sum())} 个")
