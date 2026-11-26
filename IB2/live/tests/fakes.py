"""不连网关跑执行端：Executor 的方法挂到一个假的 Strategy 上，clock / cache / 下单接口换成记账的假货。
Nautilus 的 Strategy 是 PyO3 类，clock、cache 是只读属性，不能直接替换；这里不实例化它，只借用 Executor 自己写的方法。

    ex = fake_executor(plugin, "dry", quotes={BTC: (1.0, 1.1)})
    ex.on_start(); ex.clock.run()          # 按时刻依次触发全部定时，每次触发前先跑一轮周期定时器"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from nautilus_trader.model import InstrumentId

from live import console
from live.broker.contracts import Subs, of_instrument, to_ib
from live.broker.executor import Executor
from live.core.plugin import Contract


class FakeClock:
    def __init__(self):
        self.alerts: dict = {}              # 名字 → (时刻, 回调)
        self.timers: dict = {}              # 名字 → 回调
        self.ns = 0

    def set_time_alert(self, name, t, cb):
        assert name not in self.alerts, f"time alert 重名：{name}"
        self.alerts[name] = (t, cb)

    def set_timer(self, name, interval, callback):
        self.timers[name] = callback

    def cancel_timer(self, name):
        self.timers.pop(name, None)

    def timestamp_ns(self):
        return self.ns

    def run(self, limit: int = 1000):
        for _ in range(limit):
            if not self.alerts:
                return
            for cb in list(self.timers.values()):
                cb(None)
            name = min(self.alerts, key=lambda k: self.alerts[k][0])
            _, cb = self.alerts.pop(name)
            cb(None)
        raise AssertionError("定时触发不完（死循环？）")


class FakeCache:
    def __init__(self):
        self.insts: dict = {}               # InstrumentId → instrument
        self.quotes: dict = {}              # InstrumentId → (bid, ask)

    def instruments(self):
        return list(self.insts.values())

    def instrument(self, iid):
        return self.insts.get(iid)

    def quote(self, iid):
        q = self.quotes.get(iid)
        return None if q is None else SimpleNamespace(bid_price=q[0], ask_price=q[1], ts_event=0)

    def positions_open(self):
        return []


def instrument(c: Contract):
    return SimpleNamespace(id=InstrumentId.from_str(f"{c.symbol}-{c.sec}.{c.exchange}"), info={"contract": to_ib(c)}, price_precision=2,
                           make_price=lambda px: round(px, 2))


EXECUTOR_METHODS = {k: v for k, v in vars(Executor).items() if callable(v) and k not in ("__new__", "__init__")}


class FakeExecutor(SimpleNamespace):
    """Executor 的全部方法 + 假的 Strategy 接口；calls 里记下所有对券商的调用。"""

    def request_instruments(self, client_id, params, callback):
        import json
        from live.broker.contracts import from_ib
        for d in json.loads(params["ib_contracts"]):
            c = from_ib(d)
            if c.key not in self.missing:
                i = instrument(c)
                self.cache.insts[i.id] = i
        callback(None)

    def request_instrument(self, iid, client_id, callback):
        self.cache.insts[iid] = SimpleNamespace(id=iid, info={}, price_precision=2)
        callback(None)

    def subscribe_quotes(self, iids, client_id):
        self.calls.append(("subscribe", sorted(map(str, iids))))
        for i in iids:
            c = of_instrument(self.cache.insts[i])
            if c.key in self.prices:
                self.cache.quotes[i] = self.prices[c.key]

    def unsubscribe_quotes(self, iids, client_id):
        self.calls.append(("unsubscribe", sorted(map(str, iids))))

    def submit_order(self, order, client_id):
        self.calls.append(("submit", order))

    def modify_order(self, coid, price, client_id):
        self.calls.append(("modify", coid, price))

    def cancel_order(self, coid, client_id):
        self.calls.append(("cancel", coid))


for _k, _v in EXECUTOR_METHODS.items():
    setattr(FakeExecutor, _k, _v)


def fake_executor(plugin, mode: str = "dry", quotes: dict | None = None, missing=(), secs: timedelta | None = None):
    """quotes：{Contract: (bid, ask)}，订阅时就有报价；missing：加载时找不到的合约。"""
    done = []
    ex = FakeExecutor(
        plugin=plugin, mode=mode, every=timedelta(seconds=1), allow_repeat=True, on_done=lambda: done.append(1), secs=secs,
        ids={}, pending=0, finished=False, alerts=0, working={}, subs=Subs(), watches={}, board=console.Board(), tick_key=None,
        clock=FakeClock(), cache=FakeCache(), calls=[], done=done,
        prices={c.key: q for c, q in (quotes or {}).items()}, missing={c.key for c in missing},
        order_factory=SimpleNamespace(limit=lambda iid, side, qty, px, time_in_force, tags: SimpleNamespace(
            client_order_id=f"O-{tags[0]}", instrument_id=iid, side=side, quantity=qty, price=px)))
    return ex
