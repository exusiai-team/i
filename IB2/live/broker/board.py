"""dry 报价面板：与策略无关，任何插件的 Order 都按它显示。纯格式化，不碰 Nautilus，可单测；怎么上屏见 live/console.py。

终端里挂单期内底部原地刷新（每张在看的单一行 combo，下面每条腿一行）：

JOB        LEFT  QTY  LEG                   BID     ASK     LIM  POS
iwm_fri2   0:42   x2  combo               -1.44   -1.28   -1.36  35%
                  -1  IWM 2026-11-06 276P  2.10    2.14
                  +1  IWM 2026-11-06 270P  0.70    0.82

  QTY：combo 行是组数，腿行是每组里这条腿的比例（-卖 +买）；combo 由各腿按比例合成（ask = 买进组合要付的：买腿 ask、卖腿 bid），
  单腿买 1 份时 combo 写 -；LIM 理想限价（IB 下单框里填的组合净价，负数 = 收钱）；POS = LIM 在 combo 中间价 0% → combo ask 100%
  之间走到哪了；NOTE（插件给了备注才有这列）。超过 STALE 秒没更新的腿显示成暗色。
输出不是终端时每次有变化逐单写一行 tick（与事件行同一套列，末尾带各腿报价），可 grep。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from live.console import KIND_W, table
from live.core.plugin import Contract

STALE = 5.0                                 # 秒
PRICE_W = 9


@dataclass
class LegQ:
    bid: float = 0.0
    ask: float = 0.0
    age: float | None = None                # 报价距今秒数；None = 没报价


def leg_name(c: Contract) -> str:
    """面板里的腿：期权 IWM 2026-11-06 276P，期货 ES 2026-12，外汇 EUR.USD，其余只写代码。"""
    if c.strike is not None:
        return f"{c.symbol} {c.expiry} {c.strike:g}{c.right or ''}"
    if c.expiry is not None:
        return f"{c.symbol} {c.expiry:%Y-%m}"
    return f"{c.symbol}.{c.currency}" if c.sec == "CASH" else c.symbol


def combo(ratios, qs: list[LegQ]) -> tuple[float, float] | None:
    """组合的 (bid, ask)：买进组合按 ask 付（买腿 ask、卖腿 bid），卖出按 bid 收；有腿缺报价为 None。"""
    if not all(q.bid > 0 and q.ask > 0 for q in qs):
        return None
    ask = sum(r * (q.ask if r > 0 else q.bid) for r, q in zip(ratios, qs))
    bid = sum(r * (q.bid if r > 0 else q.ask) for r, q in zip(ratios, qs))
    return bid, ask


def _px(x: float, p: int) -> str:
    return f"{x:.{p}f}" if x > 0 else "-"


class JobRow:
    """一张单的状态与整段统计（小结）。cells() 给出这一刻该填的各格。"""

    def __init__(self, name: str, legs: list[tuple[Contract, int]], precision: list[int], qty: int = 1):
        self.name, self.qty, self.prec, self.P = name, qty, precision, max(precision)
        self.ratios, self.names = [r for _, r in legs], [leg_name(c) for c, _ in legs]
        self.single = self.ratios == [1]
        self.n, self.lims, self.mids = 0, [], []

    def cells(self, left: timedelta, qs: list[LegQ], limit: float | None) -> dict:
        self.n += 1
        secs = max(math.ceil(left.total_seconds()), 0)        # 向上取整：只有真到点才显示 0:00
        P, c = self.P, combo(self.ratios, qs)
        out = {"job": self.name, "left": f"{secs // 60}:{secs % 60:02d}", "qty": f"x{self.qty}",
               "bid": "-", "ask": "-", "lim": "-", "pos": "",
               "legs": [(f"{r:+d}", n, _px(q.bid, p), _px(q.ask, p), q.age is None or q.age > STALE)
                        for r, n, q, p in zip(self.ratios, self.names, qs, self.prec)]}
        if c is not None and not self.single:
            out["bid"], out["ask"] = f"{c[0]:.{P}f}", f"{c[1]:.{P}f}"
        if c is not None and limit is not None:
            mid = (c[0] + c[1]) / 2
            out["lim"] = f"{limit:.{P}f}"
            out["pos"] = f"{(limit - mid) / (c[1] - mid):.0%}" if c[1] != mid else "-"
            self.lims.append(limit)
            self.mids.append(mid)
        return out

    def summary(self) -> dict:
        if not self.lims:
            return {"lines": self.n, "priced": 0}
        P = self.P
        return {"lines": self.n, "priced": len(self.lims), "limit": [round(min(self.lims), P), round(max(self.lims), P)],
                "mid": [round(min(self.mids), P + 1), round(max(self.mids), P + 1)], "last": self.lims[-1]}

    def summary_text(self) -> str:
        s, P = self.summary(), self.P
        if not s["priced"]:
            return f"{s['lines']} ticks, none priced"
        return (f"{s['lines']} ticks, {s['priced']} priced, lim {s['limit'][0]:.{P}f}..{s['limit'][1]:.{P}f}, "
                f"last {s['last']:.{P}f}")


def panel(rows: list[tuple[dict, str]]):
    """终端底部的面板：rows = [(JobRow.cells 的结果, 备注)]。"""
    note = any(n for _, n in rows)
    heads = ["JOB", "LEFT", "QTY", "LEG", "BID", "ASK", "LIM", "POS"] + (["NOTE"] if note else [])
    t = table(heads, [], right={"LEFT", "QTY", "BID", "ASK", "LIM", "POS"})
    for c, n in rows:
        t.add_row(c["job"], c["left"], c["qty"], "combo", c["bid"], c["ask"], c["lim"], c["pos"], *([n] if note else []))
        for r, name, b, a, stale in c["legs"]:
            t.add_row("", "", r, name, b, a, "", "", *([""] if note else []), style="dim" if stale else None)
    return t


def tick_line(now: datetime, c: dict, note: str, job_w: int) -> str:
    """不是终端时的一行：与事件行同一套列（时刻、Job、kind = tick），末尾带各腿报价。"""
    nums = "  ".join(c[k].rjust(PRICE_W) for k in ("bid", "ask", "lim"))
    legs = "  ".join(f"{r} {name} {b}/{a}" for r, name, b, a, _ in c["legs"])
    return (f"{now:%H:%M:%S}  {c['job']:<{job_w}}  {'tick':<{KIND_W}}  {c['left']:>5}  {nums}  {c['pos']:>4}"
            f"  {legs}" + (f"  {note}" if note else "")).rstrip()
