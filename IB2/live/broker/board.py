"""dry 报价表：与策略无关，任何插件的 Order 都按它打。纯格式化，不碰 Nautilus，可单测。纯 ASCII、定宽对齐（列宽只增不减，前后对得齐）。

每次有变化打一块：第一行是这一刻的行情（每个合约只报一次），下面每张在看的单一行（固定顺序），只写这张单的决定。
单子集合变了（有单开始 / 期满）或每 REHEAD 块重印一次列名。

01:18:13 | BTC 77126.75 / 77129.00 ^ | ETH 2238.60 / 2238.75 ^ | LTC 55.07 / 55.10 ^
         | job        left  legs        combo bid  combo ask        lim   pos     chg | note
         | single     0:07  +BTC                -          -   77128.35   42%   +9.56 |
         | stagger-a  0:05  -ETH +3LTC   -2073.54   -2073.30   -2073.36   50%   -0.53 |

  行情：bid / ask，动向 ^ 涨 v 跌 = 不变（中间价相对上一块）；(old) 报价超过 STALE 秒没更新，(lock) / (cross) bid 等于 / 高于 ask。
  每张单：left 挂单期剩余；legs 带符号比例（-卖 +买，+3LTC = 买 3 份）；combo 由各腿按比例合成（ask = 买进组合要付的：
  买腿 ask、卖腿 bid）；lim 理想限价（就是 IB 下单框里填的组合净价，负数 = 收钱）；pos = lim 在 combo 中间价 0% → combo ask 100%
  之间走到哪了；chg = lim 比上一块变了多少；note 是插件的备注。单腿买 1 份时 combo 就是那条腿，不另写。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from live.core.plugin import Contract

STALE = 5.0                                 # 秒
REHEAD = 20
LEAD = " " * 8                              # 与 HH:MM:SS 同宽
COLS = ("job", "left", "legs", "combo bid", "combo ask", "lim", "pos", "chg")
LEFT_ALIGNED = {"job", "legs"}
PRICES = ("combo bid", "combo ask", "lim", "chg")       # 价格列共用一个宽度（留出正负号），空着的 chg 也不会让后面变宽
FIXED = {"left": 5, "pos": 4}


@dataclass
class LegQ:
    bid: float = 0.0
    ask: float = 0.0
    age: float | None = None                # 报价距今秒数；None = 没报价


def name_of(c: Contract) -> str:
    return f"{c.strike:g}{c.right or ''}" if c.strike is not None else c.symbol


def signed(c: Contract, r: int) -> str:
    return f"{'+' if r > 0 else '-'}{abs(r) if abs(r) != 1 else ''}{name_of(c)}"


def combo(ratios, qs: list[LegQ]) -> tuple[float, float] | None:
    """组合的 (bid, ask)：买进组合按 ask 付（买腿 ask、卖腿 bid），卖出按 bid 收；有腿缺报价为 None。"""
    if not all(q.bid > 0 and q.ask > 0 for q in qs):
        return None
    ask = sum(r * (q.ask if r > 0 else q.bid) for r, q in zip(ratios, qs))
    bid = sum(r * (q.bid if r > 0 else q.ask) for r, q in zip(ratios, qs))
    return bid, ask


class JobRow:
    """一张单的状态：上一块的 lim（算 chg）与整段统计（小结）。cells() 给出这一块该填的各列。"""

    def __init__(self, name: str, legs: list[tuple[Contract, int]], precision: list[int]):
        self.name, self.ratios, self.P = name, [r for _, r in legs], max(precision)
        self.legs = " ".join(signed(c, r) for c, r in legs)
        self.single = self.ratios == [1]
        self.prev_lim, self.n, self.lims, self.mids = None, 0, [], []

    def cells(self, left: timedelta, qs: list[LegQ], limit: float | None) -> dict:
        self.n += 1
        secs = max(math.ceil(left.total_seconds()), 0)        # 向上取整：只有真到点才显示 0:00
        P, c = self.P, combo(self.ratios, qs)
        out = {"job": self.name, "left": f"{secs // 60}:{secs % 60:02d}", "legs": self.legs,
               "combo bid": "-", "combo ask": "-", "lim": "-", "pos": "", "chg": ""}
        if c is not None and not self.single:
            out["combo bid"], out["combo ask"] = f"{c[0]:.{P}f}", f"{c[1]:.{P}f}"
        if c is not None and limit is not None:
            mid = (c[0] + c[1]) / 2
            out["lim"] = f"{limit:.{P}f}"
            out["pos"] = f"{(limit - mid) / (c[1] - mid):.0%}" if c[1] != mid else "-"
            out["chg"] = "" if self.prev_lim is None or limit == self.prev_lim else f"{limit - self.prev_lim:+.{P}f}"
            self.prev_lim = limit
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
            return f"打了 {s['lines']} 块，没有一块有价"
        return (f"打了 {s['lines']} 块（有价 {s['priced']}），lim {s['limit'][0]:.{P}f} ~ {s['limit'][1]:.{P}f}，"
                f"combo 中间价 {s['mid'][0]:.{P + 1}f} ~ {s['mid'][1]:.{P + 1}f}，末价 {s['last']:.{P}f}")


class Tape:
    """整张表：行情行 + 各单的行，定宽对齐。列宽只增不减。"""

    def __init__(self):
        self.prev_mid: dict[str, float] = {}
        self.w: dict[str, int] = {k: max(len(k), FIXED.get(k, 0)) for k in COLS}
        self.mw: dict[str, list[int]] = {}               # 行情：合约名 → [名宽, 价宽]
        self.heads_for, self.blocks = None, 0

    def _fit(self, col: str, s: str) -> str:
        return s.ljust(self.w[col]) if col in LEFT_ALIGNED else s.rjust(self.w[col])

    def _market_cell(self, name: str, p: int, q: LegQ) -> str:
        w = self.mw.setdefault(name, [len(name), 0])
        if q.age is None or not (q.bid > 0 or q.ask > 0):
            return f"{name.ljust(w[0])} no quote"
        b, a = f"{q.bid:.{p}f}", f"{q.ask:.{p}f}"
        w[1] = max(w[1], len(b), len(a))
        mid, pm = (q.bid + q.ask) / 2, self.prev_mid.get(name)
        self.prev_mid[name] = mid
        move = "=" if pm is None or mid == pm else "^" if mid > pm else "v"
        flag = " (old)" if q.age > STALE else " (lock)" if q.bid == q.ask else " (cross)" if q.bid > q.ask else ""
        return f"{name.ljust(w[0])} {b.rjust(w[1])} / {a.rjust(w[1])} {move}{flag}"

    def block(self, now: datetime, market: list[tuple[str, int, LegQ]], rows: list[tuple[dict, str]]) -> str:
        """market：[(合约名, 价位小数位, 报价)]（去重、固定顺序）；rows：[(JobRow.cells 的结果, 备注)]。"""
        lines = [f"{now:%H:%M:%S} | " + " | ".join(self._market_cell(*m) for m in market)]
        before = dict(self.w)
        for cells, _ in rows:                               # 先按这一块所有行定列宽，再统一排版
            for k in COLS:
                self.w[k] = max(self.w[k], len(cells[k]))
        price = max(self.w[k] for k in PRICES)
        price = max(price, max((len(cells["lim"]) + 1 for cells, _ in rows), default=0))   # chg 比 lim 多一个正负号
        for k in PRICES:
            self.w[k] = price
        body = [" ".join(self._fit(k, cells[k]) for k in COLS) + " | " + note for cells, note in rows]
        names = tuple(cells["job"] for cells, _ in rows)
        if names != self.heads_for or self.w != before or self.blocks >= REHEAD:   # 单子或列宽变了、或隔了 REHEAD 块
            self.heads_for, self.blocks = names, 0
            lines.append(f"{LEAD} | " + " ".join(self._fit(k, k) for k in COLS) + " | note")
        self.blocks += 1
        lines += [f"{LEAD} | {b}".rstrip() for b in body]
        return "\n".join(lines)
