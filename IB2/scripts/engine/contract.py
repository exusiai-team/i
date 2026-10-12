"""合约、腿、订单。组合净价按 IBKR 约定：Σ 比例 × 腿价，买为正、卖为负（收权利金的价差净价为负）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from scripts import spec


@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiration: date
    strike: float
    right: str                          # "P" / "C"
    multiplier: int = spec.MULTIPLIER

    def __post_init__(self):
        if self.right not in ("P", "C"):
            raise ValueError(f"right must be P or C: {self.right}")

    def intrinsic(self, spot: float) -> float:
        return max(self.strike - spot, 0.0) if self.right == "P" else max(spot - self.strike, 0.0)


@dataclass(frozen=True)
class Leg:
    contract: OptionContract
    ratio: int                          # +买 / −卖，每组的张数


Legs = tuple[Leg, ...]


@dataclass(frozen=True)
class Order:
    legs: Legs
    qty: int                            # 组数
    kind: str = "market"                # "market" / "limit" / "stop"
    limit: float | None = None          # limit：组合净价上限（按上面的约定，收 1.05 写 −1.05）；stop：触发价（净价 ≥ 它就触发）
    tag: str = ""                       # 流名等，报表分组用
    trigger: str = "nat"                # stop 按什么价判断触发："nat" = 对手价净价，"mid" = 中间价净价（成交一律按对手价）
    confirm: tuple[int, int] = (0, 1)     # limit：需要穿过的最小价位数、连续有效报价分钟数

    def __post_init__(self):
        if self.qty <= 0:
            raise ValueError("qty must be positive")
        if self.kind not in ("market", "limit", "stop"):
            raise ValueError(f"unknown order kind: {self.kind}")
        if (self.kind in ("limit", "stop")) != (self.limit is not None):
            raise ValueError("limit price iff kind is 'limit' or 'stop'")
        if self.trigger not in ("nat", "mid"):
            raise ValueError(f"unknown stop trigger: {self.trigger}")
        try:
            ticks, minutes = self.confirm
        except (TypeError, ValueError):
            raise ValueError("confirm must be (ticks, minutes)")
        if not isinstance(ticks, int) or not isinstance(minutes, int) or ticks < 0 or minutes < 1:
            raise ValueError("confirm must be non-negative ticks and positive minutes")


def combo_payoff(legs: Legs, spot: float) -> float:
    """每组到期的内在价值（美元，买为正）。"""
    return sum(x.ratio * x.contract.intrinsic(spot) * x.contract.multiplier for x in legs)


def max_loss(legs: Legs, net_price: float) -> float:
    """每组最坏到期亏损（美元，正数）：开仓净价 + 到期内在价值在全部行权价与 0 处的最小值（分段线性，极值在折点）。
    只支持 put 组合与有上界的 call 组合；裸卖 call 亏损无界，报错。"""
    if any(x.contract.right == "C" for x in legs) and sum(x.ratio for x in legs if x.contract.right == "C") < 0:
        raise ValueError("unbounded loss: net short calls")
    mult = legs[0].contract.multiplier
    pts = [0.0] + [x.contract.strike for x in legs]
    worst = min(combo_payoff(legs, s) for s in pts)
    return max(net_price * mult - worst, 0.0)
