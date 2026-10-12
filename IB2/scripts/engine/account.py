"""账户：现金、持仓、盯市、在场上限、平仓（整组或部分腿）、到期现金交割、成交明细（IB2/AGENTS.md 四"账户""费用与到期"）。
  市值  每组 = Σ 比例 × 价 × 乘数（多头为正）；盯市用收盘中间价，某腿缺报价时整组沿用上次市值，从未盯市时按开仓净价。
  在场  每组最大亏损按开仓净价算（开仓时占用的风险），合计 ≤ MAX_INPLAY × 当前权益，超了拒绝开仓。
        只平掉部分腿后，剩下全是买入腿则不再占风险，否则按剩余腿的最坏到期亏损计。
  平仓  整组反向（可只平部分组数），或全部组数的部分腿反向（如到期前只买回短腿）；成交明细在持仓彻底了结时记一行，
        pnl = 开仓到了结的全部现金流，exit 依次连写（如 buyback+expiry）。
  到期  一律按标的到期日收盘价的内在价值现金交割，费用 EXERCISE_FEE。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from scripts import spec
from scripts.engine.contract import Legs, combo_payoff, max_loss
from scripts.engine.fill import Fill


@dataclass
class Position:
    id: int
    legs: Legs
    qty: int
    opened: datetime
    open_net: float
    tag: str
    fallback: bool
    cash_per: float                     # 每组到目前为止的现金流（开仓收入减费用，加上部分腿平仓的现金）
    mark: float | None = None           # 每组市值（美元）
    exits: list = field(default_factory=list)
    risk: float = field(init=False)     # 每组当前占用的风险（美元）
    legs0: Legs = field(init=False)     # 开仓时的腿
    risk0: float = field(init=False)    # 开仓时每组最大亏损

    def __post_init__(self):
        self.risk = self.risk0 = max_loss(self.legs, self.open_net)
        self.legs0 = self.legs

    @property
    def mult(self) -> int:
        return self.legs[0].contract.multiplier

    @property
    def expiration(self) -> date:
        return min(x.contract.expiration for x in self.legs)

    def value(self) -> float:
        return self.mark if self.mark is not None else self.open_net * self.mult


class Book:
    def __init__(self, capital: float):
        self.capital = capital
        self.cash = float(capital)
        self.positions: dict[int, Position] = {}
        self.trades: list[dict] = []
        self._mids: dict = {}
        self._next = 0

    # ---- 查询 ----
    def equity(self) -> float:
        return self.cash + sum(p.value() * p.qty for p in self.positions.values())

    def inplay(self) -> float:
        return sum(p.risk * p.qty for p in self.positions.values())

    def room_for(self, legs: Legs, qty: int, net: float) -> bool:
        return self.inplay() + max_loss(legs, net) * qty <= spec.MAX_INPLAY * self.equity() + 1e-9

    # ---- 变动 ----
    def open(self, fill: Fill) -> Position:
        o = fill.order
        if not self.room_for(o.legs, o.qty, fill.net):
            raise ValueError(f"in-play cap exceeded: {o.tag} × {o.qty}")
        self.cash += fill.cash
        p = Position(self._next, o.legs, o.qty, fill.at, fill.net, o.tag, fill.fallback, fill.cash / o.qty)
        self.positions[p.id] = p
        self._next += 1
        return p

    def close(self, pid: int, fill: Fill, kind: str = "close") -> None:
        p = self.positions[pid]
        o = fill.order
        mine = {(x.contract, -x.ratio) for x in p.legs}
        given = {(x.contract, x.ratio) for x in o.legs}
        if len(given) != len(o.legs) or not given <= mine:
            raise ValueError("closing order must reverse some of the position's legs")
        p.fallback = p.fallback or fill.fallback
        self.cash += fill.cash
        if given == mine:
            if o.qty > p.qty:
                raise ValueError("closing more than held")
            self._record(p, o.qty, fill.at, fill.net, p.cash_per * o.qty + fill.cash, kind)
            p.qty -= o.qty
            if p.qty == 0:
                del self.positions[pid]
            return
        if o.qty != p.qty:
            raise ValueError("partial-leg close must cover the full quantity")
        gone = {c for c, _ in given}
        p.legs = tuple(x for x in p.legs if x.contract not in gone)
        p.cash_per += fill.cash / p.qty
        p.exits.append(kind)
        p.risk = 0.0 if all(x.ratio > 0 for x in p.legs) else max_loss(p.legs, 0.0)
        px = [self._mids.get(x.contract) for x in p.legs]
        p.mark = sum(x.ratio * v for x, v in zip(p.legs, px)) * p.mult if all(v is not None for v in px) else 0.0

    def settle(self, day: date, spots: dict[str, float]) -> None:
        """到期日收盘后：到期日 ≤ day 的持仓按内在价值现金交割。"""
        for pid in [k for k, p in self.positions.items() if p.expiration <= day]:
            p = self.positions.pop(pid)
            spot = spots[p.legs[0].contract.underlying]
            pay = (combo_payoff(p.legs, spot) - spec.EXERCISE_FEE * sum(abs(x.ratio) for x in p.legs)) * p.qty
            self.cash += pay
            self._record(p, p.qty, datetime.combine(day, spec.MARKET_CLOSE), -combo_payoff(p.legs, spot) / p.mult,
                         p.cash_per * p.qty + pay, "expiry")

    def mark(self, mids: dict) -> None:
        """mids：合约 → 收盘中间价。"""
        self._mids.update(mids)
        for p in self.positions.values():
            px = [mids.get(x.contract) for x in p.legs]
            if all(v is not None for v in px):
                p.mark = sum(x.ratio * v for x, v in zip(p.legs, px)) * p.mult

    def _record(self, p: Position, q: int, at: datetime, close_net: float, pnl: float, kind: str):
        self.trades.append(dict(id=p.id, tag=p.tag, opened=p.opened, closed=at, qty=q, open_net=p.open_net,
                                close_net=close_net, risk=p.risk0,
                                pnl=pnl, exit="+".join(p.exits + [kind]), fallback=p.fallback, expiration=p.expiration,
                                legs=";".join(f"{x.ratio:+d}{x.contract.underlying}{x.contract.expiration:%y%m%d}"
                                              f"{x.contract.right}{x.contract.strike:g}" for x in p.legs0)))
