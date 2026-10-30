"""IWMW 开仓执行（Nautilus Strategy）：启动算门槛 → 开仓前预取链并订阅报价 → 开仓时刻取快照出目标单 → 下 BAG 限价单，挂到 LIMIT_TILL。

流程（每条当天该开的流各走一遍）：
  1. 启动时就查门槛（日线截至前一交易日，与盘中无关）：不过就留档；日线缺失也在启动时暴露，不拖到开仓时刻。
  2. 开仓前 PREFETCH（离开仓不到 PREFETCH 就立即）按 IWM 现价点名请求到期 E 的期权：put 覆盖 [0.92, 1.02] × 现价、
     call 覆盖 [0.98, 1.02] × 现价（平价远期要两边），订阅报价。
  3. 开仓时刻（IWM 13:30 美东，可用 at 改）取报价快照出目标单（选腿、张数、限价全在 signal 层），整份输入与结果写进流水。
  4. dry 不下单，挂单期内每 every 按两腿最新报价算理想挂单价（iwmw.work_quote，与下面的跟价同一条），有变化就打印一行，
     供手动下单照着改价；期满收工。paper / live 建价差（买长腿 +1、卖短腿 −1），按限价净价（收为负）买入，DAY 单。
     挂单不死守一个价：从中间价起挂，每 REPRICE 按两腿最新报价重算（iwmw.work_limit：k 随挂单期从 0 走到 0.5 再到 0.75，
     收的权利金不低于下单时对手价的 CREDIT_FLOOR），标的动了限价跟着动。
     到 LIMIT_TILL 的下一分钟（试单 stream：开仓后 1 分钟）撤掉没成交的部分；不另下市价单。全部成交或终结就收工。
同一天同一条流只下一次：流水里当天已有该流的 submit 就跳过（重启不重复下单）。平仓、停损、到期买回不在本文件。
关键路径与提速见 live/PERFORMANCE.md。"""
from __future__ import annotations

import json
import math
from datetime import datetime, time, timedelta, timezone

from nautilus_trader.model import (InstrumentId, OrderSide, Price, Quantity, StrategyId, TimeInForce,
                                   new_generic_spread_id)
from nautilus_trader.trading import Strategy, StrategyConfig

from live import journal
from live.config import IB_CLIENT
from live.signal import inputs, iwmw

ET = journal.ET
PUT_BAND, CALL_BAND = (0.92, 1.02), (0.98, 1.02)
PREFETCH = timedelta(minutes=2)     # 开仓前多久取链、订阅报价（实测取链 + 报价到齐约 5 s）
RETRY = timedelta(seconds=1)        # IWM 报价没到就隔这么久再预取（直到开仓时刻）；开仓时链没到齐也隔这么久再看
ENTRY_GRACE = timedelta(seconds=60) # 开仓时刻链还没到齐（启动晚、行情农场刚连上）最多再等这么久
REPRICE = timedelta(seconds=5)      # 挂单期内跟价的间隔
MAX_REJECTS = 2                     # 改单连续被拒几次就停止跟价
TERMINAL =("OrderCanceled", "OrderRejected", "OrderDenied", "OrderExpired")


def _submitted_today(stream: str) -> bool:
    p = journal.RUNS / f"{datetime.now(ET).date()}.jsonl"
    if not p.exists():
        return False
    with open(p, encoding="utf-8") as f:
        return any((r := json.loads(x))["kind"] == "submit" and r.get("stream") == stream for x in f if x.strip())


def _et_date(ns: int):
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).astimezone(ET).date()


def _right(i) -> str:
    return "P" if str(i.option_kind).endswith("PUT") else "C"


class IWMWEntry(Strategy):
    def __new__(cls, *args, **kwargs):          # PyO3 的 Strategy.__new__ 只收 config，自己的参数在 __init__ 里接
        return super().__new__(cls)

    def __init__(self, mode: str, equity: float, variant: str = iwmw.DEFAULT_VARIANT, stream: str | None = None,
                 at: time | None = None, qty: int | None = None, allow_repeat: bool = False,
                 every: timedelta = timedelta(seconds=1), on_done=None):
        """stream：只走这条流、不看星期几（paper 试单）；at：今天的开仓时刻改成这个美东时刻（给了 stream 没给 at = 20 秒后）；
        qty：张数上限（None = 按策略）；allow_repeat：不查当天是否已下过该流；every：dry 打印理想挂单价的间隔。"""
        super().__init__(StrategyConfig(strategy_id=StrategyId.from_str("IWMW-001"), order_id_tag="IWMW"))
        self.mode, self.equity, self.variant, self.stream = mode, equity, variant, stream
        self.at, self.qty_cap, self.allow_repeat, self.every = at, qty, allow_repeat, every
        self.tier = iwmw.tier_of(variant)
        self.on_done = on_done
        self.underlying: InstrumentId | None = None
        self.pending, self.finished, self.alerts = 0, False, 0
        self.working: dict = {}             # 在挂的真单：client_order_id → [张数, 已成交]

    # ---- 1. 启动：门槛、排预取与开仓时刻 ----
    def on_start(self):
        now = datetime.now(ET)
        self.today = now.date()
        years = {self.today.year} | ({self.today.year + 1} if self.today.month == 12 else set())
        self.holidays = inputs.holidays(*years)
        self.prev = iwmw.prev_trading_day(self.today, self.holidays)
        self.request_instruments(client_id=IB_CLIENT, params={"ib_contracts": json.dumps([
            {"secType": "STK", "symbol": "IWM", "exchange": "SMART", "primaryExchange": "ARCA", "currency": "USD"}])},
            callback=self._underlying_loaded)
        todo = [s for s in iwmw.streams_of(self.tier)
                if s.name == self.stream or (self.stream is None and s.weekday == self.today.weekday())]
        journal.record("start", mode=self.mode, variant=self.variant, equity=self.equity, stream=self.stream,
                       at=self.at, qty_cap=self.qty_cap, streams=[s.name for s in todo])
        if self.today in self.holidays or self.today.weekday() >= 5:
            todo = []
        last = None
        for s in todo:
            ctx = self._gate(s)
            if ctx is None:
                continue
            at = datetime.combine(self.today, self.at or iwmw.entry_time(s), ET)
            if self.stream and self.at is None:
                at = now + timedelta(seconds=20)
            if at <= now:
                journal.record("skip", stream=s.name, why="entry time passed")
                continue
            self.pending += 1
            ctx["at"] = at
            pre = max(at - PREFETCH, now + timedelta(seconds=1))
            self.clock.set_time_alert(f"prefetch-{s.name}", pre.astimezone(timezone.utc), lambda e, c=ctx: self._prefetch(c))
            self.clock.set_time_alert(f"entry-{s.name}", at.astimezone(timezone.utc), lambda e, c=ctx: self._decide(c))
            ctx["till"] = till = self._till(s, at) + timedelta(minutes=1)
            last = max(last or till, till + timedelta(minutes=1))
        if not self.pending:
            self._done()
            return
        self.clock.set_time_alert("done", last.astimezone(timezone.utc), lambda e: self._done())

    def _till(self, s, at: datetime) -> datetime:
        """挂单到这一刻（撤单在它的下一分钟）；paper / live 试单 stream 只挂 1 分钟，dry 改了时刻也给整段挂单期。"""
        if self.stream and self.mode != "dry":
            return at
        till = datetime.combine(self.today, iwmw.LIMIT_TILL[s.sym], ET)
        if self.mode == "dry":
            till = max(till, at + (till - datetime.combine(self.today, iwmw.entry_time(s), ET)))
        return max(till, at)

    def _gate(self, s) -> dict | None:
        """门槛只依赖前一交易日的日线：启动时算，开仓时刻不再碰 yfinance。过了返回该流的上下文，否则 None。"""
        if self.mode != "dry" and not self.allow_repeat and _submitted_today(s.name):
            journal.record("skip", stream=s.name, why="already submitted today")
            return None
        E = iwmw.expiry(s, self.today, self.holidays)
        if E is None:
            journal.record("skip", stream=s.name, why="holiday inside holding period")
            return None
        rv = inputs.gate_rv(self.tier.rv_gate[0], self.prev) if self.tier.rv_gate and s.weekday == 4 else None
        vix, vix3m = inputs.close_on("^VIX", self.prev), inputs.close_on("^VIX3M", self.prev)
        ok = iwmw.gate(s, self.tier, self.today, E, rv, vix, vix3m)
        journal.record("gate", stream=s.name, E=E, prev=self.prev, rv=rv, vix=vix, vix3m=vix3m, ok=ok)
        return {"s": s, "E": E, "rate": inputs.rate(self.prev), "ids": {}} if ok else None

    def _underlying_loaded(self, rid):
        for i in self.cache.instruments():
            if getattr(i, "raw_symbol", None) is not None and str(i.raw_symbol) == "IWM" and not hasattr(i, "strike_price"):
                self.underlying = i.id
                self.subscribe_quotes(i.id, client_id=IB_CLIENT)
                return
        journal.record("error", why="IWM underlying not loaded")

    def _done(self):
        if self.finished:
            return
        self.finished = True
        journal.record("done")
        if self.on_done:
            self.on_done()

    def _finish(self):
        """一条流走完（跳过、dry、真单全部成交或终结）：都走完就收工，不等 done 时刻。"""
        self.pending -= 1
        if self.pending <= 0:
            self._done()

    def _skip(self, s, why: str, **data):
        journal.record("skip", stream=s.name, why=why, **data)
        self._finish()

    def _later(self, fn, ctx):
        """RETRY 之后再调一次 fn(ctx)；time alert 的名字不能重复，用计数区分。"""
        self.alerts += 1
        t = (datetime.now(ET) + RETRY).astimezone(timezone.utc)
        self.clock.set_time_alert(f"retry-{self.alerts}", t, lambda e: fn(ctx))

    # ---- 2. 预取链与报价 ----
    def _prefetch(self, ctx):
        s, E = ctx["s"], ctx["E"]
        q = self.cache.quote(self.underlying) if self.underlying else None
        if q is None:
            if not ctx.get("waiting"):
                ctx["waiting"] = True
                journal.record("wait", stream=s.name, why="no IWM quote yet, retrying until entry time")
            if datetime.now(ET) < ctx["at"]:
                self._later(self._prefetch, ctx)
            else:
                journal.record("error", stream=s.name, why="no IWM quote by entry time")
            return
        ctx["spot"] = spot = (float(q.bid_price) + float(q.ask_price)) / 2
        exp = E.strftime("%Y%m%d")
        want = [(k, "P") for k in range(math.floor(spot * PUT_BAND[0]), math.ceil(spot * PUT_BAND[1]) + 1)]
        want += [(k, "C") for k in range(math.floor(spot * CALL_BAND[0]), math.ceil(spot * CALL_BAND[1]) + 1)]
        contracts = [{"secType": "OPT", "symbol": "IWM", "exchange": "SMART", "currency": "USD", "tradingClass": "IWM",
                      "lastTradeDateOrContractMonth": exp, "strike": float(k), "right": r} for k, r in want]
        journal.record("prefetch", stream=s.name, spot=spot, n=len(contracts))
        self.request_instruments(client_id=IB_CLIENT, params={"ib_contracts": json.dumps(contracts)},
                                 callback=lambda rid: self._chain_loaded(ctx))

    def _chain_loaded(self, ctx):
        E, ids = ctx["E"], ctx["ids"]
        for i in self.cache.instruments():
            if hasattr(i, "strike_price") and str(i.raw_symbol).startswith("IWM ") and _et_date(i.expiration_ns) == E:
                ids[(float(i.strike_price), _right(i))] = i.id
        journal.record("chain", stream=ctx["s"].name, n=len(ids))
        if ids:
            self.subscribe_quotes(list(ids.values()), client_id=IB_CLIENT)

    # ---- 3. 开仓时刻：快照 → 目标单 ----
    def _decide(self, ctx):
        s, ids = ctx["s"], ctx["ids"]
        quoted = sum(self.cache.quote(i) is not None for i in ids.values())
        if (not ids or quoted < 0.9 * len(ids)) and datetime.now(ET) < ctx["at"] + ENTRY_GRACE:   # 个别深虚值可能一直没报价
            if not ctx.get("late"):
                ctx["late"] = True
                journal.record("wait", stream=s.name, why="chain not ready at entry time", n=len(ids), quoted=quoted)
            return self._later(self._decide, ctx)
        p = self._plan(ctx)
        if p is None:
            return
        if not p.ok:
            print(f"== {s.name}：今天不开（{p.why}）", flush=True)
            self.unsubscribe_quotes(list(ids.values()), client_id=IB_CLIENT)
            return self._finish()
        ctx["legs"] = legs = (ids[(p.short, "P")], ids[(p.long, "P")])
        self.unsubscribe_quotes([iid for iid in ids.values() if iid not in legs], client_id=IB_CLIENT)
        if self.mode == "dry":
            return self._watch(ctx, p)
        spread = new_generic_spread_id([(legs[1], 1), (legs[0], -1)])
        self.request_instrument(spread, client_id=IB_CLIENT, callback=lambda rid: self._submit(ctx, spread, p))

    def _plan(self, ctx) -> iwmw.Plan | None:
        """取报价快照与账上持仓出目标单，整份输入与结果写进流水；链没到齐就跳过这条流（返回 None）。"""
        s, E, ids = ctx["s"], ctx["E"], ctx["ids"]
        if not ids:
            self._skip(s, "chain not ready at entry time")
            return None
        K, call, bid, ask = [], [], [], []
        for (k, r), iid in sorted(ids.items()):
            q = self.cache.quote(iid)
            K.append(k)
            call.append(r == "C")
            bid.append(float(q.bid_price) if q else 0.0)
            ask.append(float(q.ask_price) if q else 0.0)
        legs_held = []
        for pos in self.cache.positions_open():
            i = self.cache.instrument(pos.instrument_id)
            if i is not None and hasattr(i, "strike_price") and _et_date(i.expiration_ns) > self.today:
                legs_held.append((_et_date(i.expiration_ns), float(i.strike_price), _right(i), int(pos.signed_qty)))
        book, inplay = iwmw.book_terms(legs_held)
        p = iwmw.plan(s, self.tier, datetime.now(ET), E, K, call, bid, ask, ctx["rate"], self.equity, book, inplay)
        if p.ok and self.qty_cap is not None and p.qty > self.qty_cap:
            p.caps["manual"] = p.qty = self.qty_cap
        journal.record("plan", stream=s.name, plan=p, spot=ctx.get("spot"), rate=ctx["rate"], equity=self.equity,
                       held=legs_held, inplay=inplay, chain={"K": K, "call": call, "bid": bid, "ask": ask})
        return p

    # ---- 4. 挂单期：dry 打印理想挂单价；paper / live 下单、跟价、到期撤单 ----
    def _leg_quotes(self, legs):
        qs = [self.cache.quote(i) for i in legs]
        return tuple(float(q.bid_price) if q else 0.0 for q in qs), tuple(float(q.ask_price) if q else 0.0 for q in qs)

    def _watch(self, ctx, p: iwmw.Plan):
        s, t0, till = ctx["s"], datetime.now(ET), ctx["till"]
        print(f"== {s.name} 到期 {p.E}：卖 {p.short:g}P / 买 {p.long:g}P × {p.qty} 组（BAG 买入，净价为负 = 收权利金）\n"
              f"   下单时对手价 {p.net:+.2f}，权利金底线 {iwmw.credit_floor(p):+.2f}（{iwmw.CREDIT_FLOOR:g} × 对手价），"
              f"挂单期 {t0:%H:%M:%S} → {till:%H:%M:%S} 美东", flush=True)
        last = [None]
        self.clock.set_timer(f"watch-{s.name}", self.every, callback=lambda e: self._show(p, ctx["legs"], t0, till, last))
        self.clock.set_time_alert(f"watch-end-{s.name}", till.astimezone(timezone.utc), lambda e: self._unwatch(s))

    def _show(self, p: iwmw.Plan, legs, t0: datetime, till: datetime, last: list):
        """两腿报价或理想价有变化才打一行。"""
        now = datetime.now(ET)
        bid, ask = self._leg_quotes(legs)
        q = iwmw.work_quote(p, bid, ask, (now - t0) / (till - t0))
        if (key := (bid, ask, q and q["limit"])) == last[0]:
            return
        last[0] = key
        head = f"{now:%H:%M:%S}  卖 {p.short:g}P {bid[0]:.2f}/{ask[0]:.2f}  买 {p.long:g}P {bid[1]:.2f}/{ask[1]:.2f}"
        print(f"{head}  | 缺报价" if q is None else
              f"{head}  | 对手 {q['nat']:+.2f}  中间 {q['mid']:+.3f}  k {q['k']:.2f}"
              f"  → 挂 {q['limit']:+.2f}（收 {-q['limit']:.2f}）× {p.qty}", flush=True)

    def _unwatch(self, s):
        self.clock.cancel_timer(f"watch-{s.name}")
        print(f"== {s.name}：挂单期满", flush=True)
        self._finish()

    def _submit(self, ctx, spread: InstrumentId, p: iwmw.Plan):
        s = ctx["s"]
        if self.cache.instrument(spread) is None:
            return self._skip(s, "spread instrument not loaded", spread=str(spread))
        bid, ask = self._leg_quotes(ctx["legs"])
        px = iwmw.work_limit(p, bid, ask, 0.0) or p.limit            # 从中间价起挂
        # IB 不收 GTD 的组合单（paper 实测回 inactive、无错误码）：挂 DAY 单，到 till 由本策略撤
        o = self.order_factory.limit(spread, OrderSide.BUY, Quantity.from_int(p.qty), Price(px, 2),
                                     time_in_force=TimeInForce.DAY, tags=[s.name])
        coid = o.client_order_id
        journal.record("submit", stream=s.name, spread=str(spread), qty=p.qty, limit=px, plan_limit=p.limit,
                       till=ctx["till"], client_order_id=str(coid))
        self.working[coid] = {"qty": p.qty, "filled": 0, "live": px, "busy": True, "rejects": 0, "p": p,
                              "legs": ctx["legs"], "t0": datetime.now(ET), "till": ctx["till"]}
        self.submit_order(o, client_id=IB_CLIENT)
        self.clock.set_timer(f"work-{coid}", REPRICE, callback=lambda e: self._work(coid))
        self.clock.set_time_alert(f"cancel-{coid}", ctx["till"].astimezone(timezone.utc), lambda e: self._expire(coid))

    def _work(self, coid):
        """每 REPRICE 按两腿此刻报价重算限价（iwmw.work_limit），与 IB 已确认的价不同就改单；上一次改单没回音前不再改，
        连续被拒 MAX_REJECTS 次就停止跟价（原价挂到期满）。"""
        w = self.working.get(coid)
        if w is None or w["busy"] or w["rejects"] >= MAX_REJECTS:
            return
        now = datetime.now(ET)
        frac = (now - w["t0"]) / (w["till"] - w["t0"])
        bid, ask = self._leg_quotes(w["legs"])
        px = iwmw.work_limit(w["p"], bid, ask, frac)
        if px is None or px == w["live"]:
            return
        journal.record("reprice", client_order_id=str(coid), frac=round(frac, 3), k=round(iwmw.work_k(frac), 3),
                       old=w["live"], new=px, bid=bid, ask=ask)
        w["busy"] = True
        self.modify_order(coid, price=Price(px, 2), client_id=IB_CLIENT)

    def _expire(self, coid):
        if coid in self.working:
            journal.record("expire", client_order_id=str(coid), filled=self.working[coid]["filled"])
            self.cancel_order(coid, client_id=IB_CLIENT)

    def on_order_event(self, e):
        """只用事件本身记账：Nautilus 分发订单事件时 Rust 端正可变借用 cache，这里读 cache 会抛 Already mutably borrowed。
        价差的腿成交是 -LEG- 单号，不在 working 里。"""
        name, coid = type(e).__name__, e.client_order_id
        journal.record("order", event=name, detail=str(e))
        w = self.working.get(coid)
        if w is None:
            return
        if name in ("OrderAccepted", "OrderUpdated"):
            w["busy"] = False
            if name == "OrderUpdated" and e.price is not None:
                w["live"], w["rejects"] = float(e.price), 0
        elif name == "OrderModifyRejected":        # 中文界面的网关会拒改单（deltaNeutralOrderType 回传成中文），见 PERFORMANCE.md
            w["busy"], w["rejects"] = False, w["rejects"] + 1
        elif name == "OrderFilled":
            w["filled"] += int(e.last_qty)
        if w["filled"] >= w["qty"] or name in TERMINAL:
            del self.working[coid]
            self.clock.cancel_timer(f"work-{coid}")
            self._finish()
