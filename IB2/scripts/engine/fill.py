"""成交规则（IB2/AGENTS.md 四"成交"）：只认真实报价，不加任何 slip 假设。
  市价单  按下单时刻对手价：买的腿按 ask、卖的腿按 bid。
  限价单  下单时刻已可成交 → 按当时对手价（不比限价差）；否则挂着，此后第一个对手价净价 ≤ 限价的时刻按限价成交；
          一直没触及就不成交。没有报价（NaN 或 ≤ 0）的时刻跳过。
条件单  （stop，#41 记录 63）逐分钟看触发价（对手价或中间价净价），第一个 ≥ 触发价的时刻起，按第一个可成交的对手价成交；
          不按触发价成交，没触发就不成交。
报价的取法（哪一分钟、退回 EOD）由 backtest 负责，这里只做纯计算。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from scripts import spec
from scripts.engine.contract import Legs, Order


@dataclass(frozen=True)
class Fill:
    order: Order
    at: datetime
    net: float          # 组合净价（买为正）
    fee: float          # 美元
    fallback: bool      # True = 下单时刻没有报价，按策略声明退回 EOD 盘口成交

    @property
    def qty(self) -> int:
        return self.order.qty

    @property
    def cash(self) -> float:
        """账户现金变化（美元）：卖出收钱为正。"""
        return -self.net * self.order.legs[0].contract.multiplier * self.qty - self.fee


def _ratios(legs: Legs) -> np.ndarray:
    return np.array([x.ratio for x in legs], dtype=float)


def executable_net(legs: Legs, bid, ask):
    """对手价净价。bid / ask 形状 (腿,) 或 (腿, 时刻)；有腿缺报价时为 NaN。
    一维（某一时刻）走标量循环：回测里调几十万次、每次只有两三条腿，numpy 小数组的固定开销比计算本身大；
    累加顺序与 numpy 对少于 8 个元素的求和相同（0.0 起逐个加），结果逐位一致（30 万组随机报价核对过）。"""
    if np.ndim(bid) == 1:
        tot = 0.0
        for x, b, a in zip(legs, bid, ask):
            p = float(a if x.ratio > 0 else b)
            if not (p > 0 and math.isfinite(p)):
                return math.nan
            tot += x.ratio * p
        return tot
    r = _ratios(legs).reshape((-1,) + (1,) * (np.ndim(bid) - 1))
    bid, ask = np.asarray(bid, float), np.asarray(ask, float)
    px = np.where(r > 0, ask, bid)
    ok = np.all(np.isfinite(px) & (px > 0), axis=0)
    return np.where(ok, (r * px).sum(axis=0), np.nan)


def _fee(order: Order) -> float:
    return spec.FEE_PER_CONTRACT * sum(abs(x.ratio) for x in order.legs) * order.qty


def fill_market(order: Order, bid, ask, at: datetime, fallback: bool = False) -> Fill | None:
    net = float(executable_net(order.legs, bid, ask))
    if not np.isfinite(net):
        return None
    return Fill(order, at, net, _fee(order), fallback)


def fill_limit_path(order: Order, bid, ask, times, fallback: bool = False) -> Fill | None:
    """bid / ask 形状 (腿, 时刻)，times[0] 是下单时刻。
    order.confirm = (穿过的最小价位数、连续有效报价分钟数)；默认 (0, 1) 保持原规则。
    一分钟确认在首个有效报价就可成交时按对手价，确认等待后按限价成交。
    """
    if order.kind != "limit":
        raise ValueError("fill_limit_path needs a limit order")
    ticks, needed = order.confirm
    net = executable_net(order.legs, bid, ask)
    threshold = order.limit - ticks * spec.PRICE_TICK
    good = np.isfinite(net) & (net <= threshold + 1e-9)
    if needed == 1:
        hit = np.flatnonzero(good)
        if not len(hit):
            return None
        k = int(hit[0])
        first_quoted = np.flatnonzero(np.isfinite(net))
        px = float(net[k]) if len(first_quoted) and k == int(first_quoted[0]) else order.limit
        return Fill(order, times[k], px, _fee(order), fallback)
    run = 0
    for k, ok in enumerate(good):
        run = run + 1 if ok else 0
        if run >= needed:
            return Fill(order, times[k], float(order.limit), _fee(order), fallback)
    return None


def mid_net(legs: Legs, bid, ask):
    """中间价净价，形状同 executable_net；有腿没有有效报价（ask > 0 且 bid ≥ 0）时为 NaN。"""
    r = _ratios(legs).reshape((-1,) + (1,) * (np.ndim(bid) - 1))
    bid, ask = np.asarray(bid, float), np.asarray(ask, float)
    ok = np.all(np.isfinite(bid) & np.isfinite(ask) & (ask > 0) & (bid >= 0), axis=0)
    return np.where(ok, (r * (bid + ask) / 2).sum(axis=0), np.nan)


def fill_stop_path(order: Order, bid, ask, times, fallback: bool = False) -> Fill | None:
    """bid / ask 形状 (腿, 时刻)，times[0] 是下单时刻。触发后在触发那一分钟或之后第一个可成交的分钟按对手价成交。"""
    if order.kind != "stop":
        raise ValueError("fill_stop_path needs a stop order")
    net = executable_net(order.legs, bid, ask)
    trig = net if order.trigger == "nat" else mid_net(order.legs, bid, ask)
    hit = np.flatnonzero(np.isfinite(trig) & (trig >= order.limit - 1e-9))
    if not len(hit):
        return None
    ok = np.flatnonzero(np.isfinite(net[hit[0]:]))
    if not len(ok):
        return None
    k = int(hit[0] + ok[0])
    return Fill(order, times[k], float(net[k]), _fee(order), fallback)
