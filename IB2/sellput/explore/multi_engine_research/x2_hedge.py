"""探索 X2：B4/B4X 在场价差的 delta 对冲叠加（微型股指期货 M2K/MES，用 ETF 复权收盘变化代理；不借券）。

机制假设：B4 的深回撤来自周末/周一向下跳空穿越短腿；在场账本净多头 delta（每组 ≈ 0.15–0.2Δ × 100 股），
收盘按真实 EOD 链的 delta 做空 h × 账本 delta（每张 M2K ≈ 50 股 IWM、MES ≈ 50 股 SPY），下一收盘重算。
代价：上跳时对冲亏损、日常持有成本（周末漂移为正时）、佣金与滑点。尾部预算不变（对冲不进 tail 账本，不放大仓位）。

预注册（2026-09-30，跑任何 X2 结果之前）：
  h ∈ {0.5, 1.0}；合约取整 round；成本 base = $0.85/张/边 + 1 tick，stress = $1.70 + 2 tick（M2K tick $0.50、MES $1.25），
  与期权 slip 0.5 / 1.0 配对；保证金 M2K $1,000、MES $2,500/张，只能用空闲现金（权益 − 价差最大亏损之和），不足则削张数。
  判定：12 条件 年化 ≥ 且 回撤不深（对同档基线）；账户情景（原下跌集合 + 对称上涨 +2%…+12%）最坏值不差于基线同集合最坏值。
  若对冲只降回撤、年化下降，则记为防御备选，并与 F2 前沿比较；不追加 h 以外的变体。
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl

import common as C

MULT = {"IWM": 50, "SPY": 50}                 # 1 张 M2K ≈ 50 股 IWM；1 张 MES ≈ 50 股 SPY
TICK = {"IWM": 0.50, "SPY": 1.25}             # 每张每 tick 美元
MARGIN = {"IWM": 1000.0, "SPY": 2500.0}
COST = {0.5: (0.85, 1.0), 1.0: (1.70, 2.0)}   # slip → (佣金/张/边, tick 数)


def delta_table(trades) -> dict:
    """{(sym, date, exp, strike): put delta}：只取 B4 交易用到的 (到期, 行权价)。"""
    need = {}
    for tr in trades:
        s = tr.info["stream"]
        sym = "IWM" if s.startswith("iwm") else "SPY"
        for l in tr.legs:
            need.setdefault(sym, set()).add((l.exp, l.strike))
    out = {}
    for sym, pairs in need.items():
        keys = pl.DataFrame({"expiration": [p[0] for p in pairs], "strike": [p[1] for p in pairs]})
        d = (pl.scan_parquet(C.OPT / "_enriched" / f"{sym}_dte50.parquet")
             .filter(pl.col("right") == "P").select("date", "expiration", "strike", "delta")
             .join(keys.lazy(), on=["expiration", "strike"]).collect())
        for dt, e, k, dl in d.iter_rows():
            if dl is not None and np.isfinite(dl):
                out[(sym, dt, e, k)] = dl
    return out


def book_delta(open_pos, t, dtab, last):
    """收盘 t 的账本 delta 股数（按标的）；缺当天 delta 用该腿最近一次已知值。"""
    out = {"IWM": 0.0, "SPY": 0.0}
    for tr, u in open_pos:
        sym = "IWM" if tr.info["stream"].startswith("iwm") else "SPY"
        for l in tr.legs:
            k = (sym, t, l.exp, l.strike)
            dl = dtab.get(k)
            if dl is None:
                dl = last.get((sym, l.exp, l.strike), 0.0)
            else:
                last[(sym, l.exp, l.strike)] = dl
            out[sym] += u * l.qty * dl * 100
    return out
