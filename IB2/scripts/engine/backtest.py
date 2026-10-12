"""回测循环与给策略用的接口（模拟券商）。
  每个交易日：按策略的 times(day) 依次回调 on_time(bt)；收盘后到期持仓按标的收盘价现金交割，其余按 EOD 中间价盯市，记一行净值。
  bt.submit(order)  开新仓。市价单按 bt.now 的报价成交（收盘时刻用 EOD 盘口）；限价单从 bt.now 起逐分钟看真实报价，
                    到 good_till（默认收盘）为止；没有报价时按策略的 fallback_eod 退回当天 EOD 盘口并打标记，否则拒单。
                    在场上限不够也拒单。拒单与退回都记进 events。
  bt.close(pid)     按反向腿平掉（可部分），成交规则同上。order_kind="stop" 是条件单（#41 记录 63）：从 bt.now 起逐分钟看
                    触发价到 good_till，触发那一分钟按对手价成交（成交时刻记实际分钟）；没触发就不成交，不退回 EOD、不记事件。"""
from __future__ import annotations

from datetime import date, datetime, time

import numpy as np
import polars as pl

from scripts import spec
from scripts.engine.account import Book
from scripts.engine.contract import Leg, Order
from scripts.engine.fill import Fill, fill_limit_path, fill_market, fill_stop_path
from scripts.engine.market import Market, MarketView
from scripts.engine.result import EQUITY_SCHEMA, EVENT_SCHEMA, TRADE_SCHEMA, Result


class Broker:
    def __init__(self, market: Market, strategy, capital: float):
        self.market, self.strategy = market, strategy
        self.book = Book(capital)
        self.now: datetime | None = None
        self.view: MarketView | None = None
        self.events: list[dict] = []
        self.prev_equity = float(capital)       # 上一个交易日收盘后的权益

    def _event(self, kind: str, tag: str, detail: str = ""):
        self.events.append(dict(at=self.now, kind=kind, tag=tag, detail=detail))

    # ---- 成交 ----
    def _execute(self, order: Order, good_till: time | None) -> Fill | None:
        day, at = self.now.date(), self.now.time()
        contracts = [x.contract for x in order.legs]
        if order.kind == "stop":
            if at >= spec.MARKET_CLOSE:
                raise ValueError("stop orders are intraday only")
            times, pb, pa = self.market.minute_path(contracts, day, at, good_till or spec.MARKET_CLOSE)
            return fill_stop_path(order, pb, pa, times) if times else None
        if at >= spec.MARKET_CLOSE:
            bid, ask = self.market.quotes(contracts, day, None)
            f = fill_market(order, bid, ask, self.now) if order.kind == "market" else \
                fill_limit_path(order, bid[:, None], ask[:, None], [self.now])
        elif order.kind == "market":
            bid, ask = self.market.quotes(contracts, day, at)
            if not np.all(np.isfinite(bid)):
                times, pb, pa = self.market.minute_path(contracts, day, at, at)
                if times:
                    bid, ask = pb[:, 0], pa[:, 0]
            f = fill_market(order, bid, ask, self.now)
        else:
            times, pb, pa = self.market.minute_path(contracts, day, at, good_till or spec.MARKET_CLOSE)
            f = fill_limit_path(order, pb, pa, times) if times else None
            if f is None and times:
                self._event("limit_unfilled", order.tag)
                return None
        if f is None and self.strategy.fallback_eod and at < spec.MARKET_CLOSE:
            bid, ask = self.market.quotes(contracts, day, None)
            f = fill_market(order, bid, ask, self.now, fallback=True) if order.kind == "market" else \
                fill_limit_path(order, bid[:, None], ask[:, None], [self.now], fallback=True)
            if f is not None:
                self._event("fallback_eod", order.tag)
        if f is None:
            self._event("no_quote", order.tag)
        return f

    def submit(self, order: Order, good_till: time | None = None) -> Fill | None:
        f = self._execute(order, good_till)
        if f is None:
            return None
        if not self.book.room_for(order.legs, order.qty, f.net):
            self._event("reject_room", order.tag, f"qty={order.qty}")
            return None
        self.book.open(f)
        return f

    def close(self, pid: int, qty: int | None = None, kind: str = "close", order_kind: str = "market",
              limit: float | None = None, good_till: time | None = None, legs=None, trigger: str = "nat") -> Fill | None:
        """legs 不给 = 整组反向；给了 = 只平这几条腿（必须是持仓腿的反向，组数取全部）。"""
        p = self.book.positions[pid]
        if legs is None:
            legs = tuple(Leg(x.contract, -x.ratio) for x in p.legs)
        else:
            qty = p.qty
        f = self._execute(Order(tuple(legs), qty or p.qty, order_kind, limit, p.tag, trigger), good_till)
        if f is not None:
            self.book.close(pid, f, kind)
        return f

    # ---- 收盘 ----
    def end_of_day(self, day: date) -> dict:
        exp = {p.legs[0].contract.underlying for p in self.book.positions.values() if p.expiration <= day}
        spots = {}
        for u in exp:
            px = self.market.close(Market.settle_ticker(u), day)
            if px is None:
                raise KeyError(f"no settlement close for {u} on {day}")
            spots[u] = px
        self.book.settle(day, spots)
        cons = list({x.contract for p in self.book.positions.values() for x in p.legs})
        if cons:
            bid, ask = self.market.quotes(cons, day, None)
            mids = {c: (b + a) / 2 for c, b, a in zip(cons, bid, ask) if np.isfinite(a) and a > 0 and np.isfinite(b)}
            self.book.mark(mids)
        return dict(date=day, equity=self.book.equity(), cash=self.book.cash, inplay=self.book.inplay(),
                    n_pos=len(self.book.positions))


def _window(window) -> tuple[date, date]:
    if isinstance(window, str):
        return spec.WINDOWS[window]
    return tuple(window)


def backtest(strategy, market: Market, capital: float = spec.CAPITAL, window="FULL") -> Result:
    a, b = _window(window)
    strategy.reset()
    bt = Broker(market, strategy, capital)
    rows = []
    for day in market.days(a, b):
        for at in sorted(strategy.times(day)):
            bt.now = datetime.combine(day, at)
            bt.view = MarketView(market, bt.now)
            strategy.on_time(bt)
        bt.now = datetime.combine(day, spec.MARKET_CLOSE)
        rows.append(bt.end_of_day(day))
        bt.prev_equity = rows[-1]["equity"]
    meta = dict(strategy=strategy.name, params={k: str(v) for k, v in getattr(strategy, "params", {}).items()},
                capital=capital, window=[str(a), str(b)], fallback_eod=strategy.fallback_eod)
    return Result(pl.DataFrame(rows, schema=EQUITY_SCHEMA), pl.DataFrame(bt.book.trades, schema=TRADE_SCHEMA),
                  pl.DataFrame(bt.events, schema=EVENT_SCHEMA), meta)
