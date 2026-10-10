"""演练出单：用历史数据重放某一天，给定当天开盘前的权益与在场持仓，列出策略在各时刻会下的单（与回测同一套代码）。
订单按当时真实报价试成交，列出预计净价；不连券商。实盘接入（如 IBKR / NautilusTrader）时把 PlanBroker 换成真实下单即可。"""
from __future__ import annotations

from datetime import date, datetime

from scripts import spec
from scripts.engine.backtest import Broker
from scripts.engine.fill import Fill
from scripts.engine.contract import Order
from scripts.engine.market import Market, MarketView


class PlanBroker(Broker):
    def __init__(self, market: Market, strategy, equity: float):
        super().__init__(market, strategy, equity)
        self.prev_equity = float(equity)
        self.orders: list[dict] = []

    def _log(self, action: str, f: Fill | None, order: Order):
        if f is not None:
            self.orders.append(dict(at=self.now, action=action, tag=order.tag, qty=order.qty, net=f.net,
                                    fallback=f.fallback, legs=order.legs))

    def submit(self, order: Order, good_till=None):
        f = super().submit(order, good_till)
        self._log("open", f, order)
        return f

    def close(self, pid: int, *a, **k):
        p = self.book.positions[pid]
        f = super().close(pid, *a, **k)
        self._log(k.get("kind", "close"), f, Order(p.legs, p.qty, tag=p.tag))
        return f


def plan(strategy, market: Market, day: date, equity: float, positions: list[dict] | None = None) -> list[dict]:
    """positions：[{legs, qty, open_net, tag}]，按开仓净价记入账户（只用来占额度、算尾部、判断平仓）。"""
    strategy.reset()
    bt = PlanBroker(market, strategy, equity)
    for p in positions or []:
        _hold(bt, Order(p["legs"], p["qty"], tag=p.get("tag", "")), p["open_net"], day)
    for at in sorted(strategy.times(day)):
        bt.now = datetime.combine(day, at)
        bt.view = MarketView(market, bt.now)
        strategy.on_time(bt)
    return bt.orders


def _hold(bt, o: Order, net: float, day: date):
    """记入已有持仓：现金 + 持仓市值（按开仓净价）= 给定权益不变；不查在场上限（权益下降后可能已超）。"""
    from scripts.engine.account import Position
    p = Position(bt.book._next, o.legs, o.qty, datetime.combine(day, spec.MARKET_CLOSE), net, o.tag, False,
                 -net * o.legs[0].contract.multiplier)
    bt.book.cash += p.cash_per * o.qty
    bt.book.positions[p.id] = p
    bt.book._next += 1
