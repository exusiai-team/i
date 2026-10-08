"""结构构造（按 delta / 行权价宽度选腿）与扫描口径。

扫描口径：每个入场日开 1 笔，每笔按“最大亏损 = 1 美元”定量（不复利）→ 逐日 P&L 序列。
  cap      = 平均在场最大亏损（美元）= 需要的风险资本
  ann      = 年化 P&L / cap
  mdd      = 累计 P&L 最大回撤 / cap
  ratio    = ann / |mdd|（与杠杆无关，用来排序）
样本内 IS = 2023-06-01..2025-06-30；样本外 OOS = 2025-07-01 之后。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from bt import Book, Leg

IS_END = date(2025, 6, 30)
OOS_START = date(2025, 7, 1)


def vertical(b: Book, t, E, right, delta, width_pct):
    """卖 |delta| 的 right，买更虚值 width_pct×F 处的保护腿。"""
    s = b.by_delta(t, E, right, -delta if right == "P" else delta)
    if s is None or not np.isfinite(s["F"]):
        return None
    k = s["strike"] - width_pct * s["F"] if right == "P" else s["strike"] + width_pct * s["F"]
    l = b.by_strike(t, E, right, k)
    if l is None or l["strike"] == s["strike"]:
        return None
    return [Leg(E, right, s["strike"], -1), Leg(E, right, l["strike"], 1)]


def build(b: Book, t, spec: dict):
    """spec: dte, lo, hi, put=(delta, width) 或 None, call=(delta, width) 或 None。"""
    if "h" in spec:        # 到期 = 之后第 h 个交易日（必须挂牌且有结算价）
        i = b.di.get(t)
        if i is None or i + spec["h"] >= len(b.dates):
            return None
        E = b.dates[i + spec["h"]]
        day = b.by_date.get(t)
        if day is None or E not in b.settle or not (day["expiration"] == E).any():
            return None
        if "max_gap" in spec and (E - t).days > spec["max_gap"]:     # 例：周末流排除长周末（周五→周二）
            return None
    else:
        E = b.expiry(t, spec["dte"], spec.get("lo"), spec.get("hi"))
    if E is None:
        return None
    legs = []
    for right in ("P", "C"):
        p = spec.get("put" if right == "P" else "call")
        if p:
            v = vertical(b, t, E, right, *p)
            if v is None:
                return None
            legs += v
    return legs or None


def daily_pnl(trades, cal) -> tuple[np.ndarray, np.ndarray]:
    """每笔按 1 美元风险：逐日 P&L 与在场风险。"""
    ix = {d: i for i, d in enumerate(cal)}
    pnl, risk = np.zeros(len(cal)), np.zeros(len(cal))
    for tr in trades:
        u = 1.0 / tr.risk
        ks = [ix[d] for d in tr.dates if d in ix]
        for k, v in zip(ks, tr.pnl):
            pnl[k] += u * v
        if ks:
            risk[ks[0]:ks[-1]] += 1.0   # 平仓当天不再占用
    return pnl, risk


def metrics(pnl, risk, cal, start=None, end=None) -> dict:
    c = np.array(cal)
    m = np.ones(len(c), bool)
    if start:
        m &= c >= start
    if end:
        m &= c <= end
    p, r = pnl[m], risk[m]
    if len(p) < 20 or r.mean() <= 0:
        return {}
    cap = r.mean()
    cum = np.cumsum(p)
    dd = (cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min()
    ann = p.mean() * 252 / cap
    return {"cap": cap, "ann": ann, "mdd": dd / cap, "ratio": ann / (-dd / cap) if dd < 0 else np.inf,
            "sharpe": p.mean() / p.std() * np.sqrt(252) if p.std() > 0 else np.nan, "worst_d": p.min() / cap,
            "peak_risk": r.max() / cap}


def trade_table(trades) -> pl.DataFrame:
    return pl.DataFrame({
        "t0": [t.t0 for t in trades], "exit_date": [t.dates[-1] for t in trades], "exit": [t.exit for t in trades],
        "credit": [-t.cost0 for t in trades], "risk": [t.risk for t in trades], "pnl": [t.total for t in trades],
        "K": [t.legs[0].strike for t in trades], "E": [t.legs[0].exp for t in trades],
    }).with_columns((pl.col("pnl") / pl.col("risk")).alias("ret"))
