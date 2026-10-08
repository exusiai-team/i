"""M1 / M3 信号（registry.json 的 M1_rules / M3_rules）。只用 t 日收盘及以前的复权价；每个目标带 available_at = t，
最早执行在下一个交易日开盘（由 ledger 负责）。
"""
from __future__ import annotations

from datetime import date

import numpy as np

import common as C

M1_UNIVERSE = ("SPY", "QQQ", "TLT", "GLD", "XLE")
M1_CAPS = (({"SPY", "QQQ"}, 0.40), ({"TLT"}, 0.40), ({"GLD"}, 0.40), ({"XLE"}, 0.20))
M3_UNIVERSE = ("SPY", "QQQ", "IWM")


class Panel:
    """若干标的在同一日历上的 adj/open/close 矩阵（日历 = SPY 交易日 ∩ 各标的上市后；缺值 NaN）。"""

    def __init__(self, tickers, start: date | None = None, end: date | None = None):
        self.tickers = tuple(tickers)
        cal = C.trading_days("SPY", start, end)
        self.dates = cal
        self.ix = {d: i for i, d in enumerate(cal)}
        n = len(cal)
        self.adj, self.open, self.close = (np.full((n, len(self.tickers)), np.nan) for _ in range(3))
        self.div = [dict() for _ in self.tickers]
        for j, tk in enumerate(self.tickers):
            d = C.daily(tk)
            for dt, o, c, a in zip(d["date"].to_list(), d["open"].to_numpy(), d["close"].to_numpy(), d["adj"].to_numpy()):
                i = self.ix.get(dt)
                if i is not None:
                    self.adj[i, j], self.open[i, j], self.close[i, j] = a, o, c
            self.div[j] = {k: v for k, v in C.dividends(tk).items() if k in self.ix}

    def week_last(self) -> set:
        """每个 ISO 周的最后一个交易日。"""
        out = set()
        for a, b in zip(self.dates, self.dates[1:]):
            if a.isocalendar()[:2] != b.isocalendar()[:2]:
                out.add(a)
        return out


def m1_weights(P: Panel, i: int, lookback: int, force_on: bool = False) -> np.ndarray | None:
    """第 i 个交易日收盘的 M1 目标权重（与 P.tickers 同序）；历史不足返回 None。force_on=True = 被动对照（信号恒为 1）。"""
    need = max(lookback, 60)
    if i < need:
        return None
    a = P.adj[i - need:i + 1]
    if np.isnan(a).any():
        return None
    mom = a[-1] / a[-1 - lookback] - 1
    r = a[-60:] / a[-61:-1] - 1                                 # 60 个日收益（截至 t）
    vol = np.maximum(r.std(axis=0, ddof=1) * np.sqrt(252), 0.05)
    w = (1 / vol) / (1 / vol).sum()
    if not force_on:
        w = w * (mom > 0)
    for group, cap in M1_CAPS:
        idx = [P.tickers.index(t) for t in group]
        s = w[idx].sum()
        if s > cap:
            w[idx] *= cap / s
    cov = np.cov(r, rowvar=False, ddof=1) * 252
    sp = float(np.sqrt(max(w @ cov @ w, 0.0)))
    if sp > 0.08:
        w = w * (0.08 / sp)
    return w


def m3_signal(P: Panel, i: int, th: float) -> int | None:
    """第 i 日收盘的 M3 入场信号：返回标的列号，或 None。"""
    if i < 201:
        return None
    best, score = None, 0.0
    for j in range(len(P.tickers)):
        a = P.adj[i - 200:i + 1, j]
        if np.isnan(a).any():
            continue
        if not a[-1] > a[-200:].mean():
            continue
        r = a[1:] / a[:-1] - 1                                  # r[-1] = 当日收益
        sig = r[-21:-1].std(ddof=1)                             # 截至 t−1 的 20 日
        if not sig > 0:
            continue
        z = r[-1] / sig
        if r[-1] < -th * sig and (best is None or z < score):   # 平手保留先出现的（SPY、QQQ、IWM 顺序）
            best, score = j, z
    return best


def m3_exit_signal(P: Panel, i: int, j: int) -> bool:
    """收盘复权价回到 5 日均价之上。"""
    a = P.adj[i - 4:i + 1, j]
    return bool(a[-1] > a.mean())
