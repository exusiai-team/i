"""通用执行端（Nautilus Strategy + IB）：按 live/core/plugin.py 的约定驱动任意策略插件。策略里没有任何 Nautilus 代码，
这里也没有任何策略逻辑：取链、订阅报价、到点快照、dry 打印、下 BAG / 单腿限价单、跟价、到期撤单、收工。

每个 Job：
  1. Job.prefetch（默认开仓前 PREFETCH）起每 RETRY 调 plugin.chain，拿到合约清单就点名加载、订阅报价。
  2. Job.at：报价到齐九成（最多再等 ENTRY_GRACE）取快照调 plugin.decide；不要的报价退订。
  3. dry 每 every 打一行（报价或理想价变了才打），到 Job.till 收；paper / live 按 Order.limit(…, 0) 起挂 DAY 单，
     每 REPRICE 跟价，到 Job.till 撤掉未成交部分。全部成交或终结就收工。
paper / live 同一天同名 Job 只下一次（流水里已有该 Job 的 submit 就跳过，重启不重复下单；--allow-repeat 例外）。
关键路径与提速见 live/PERFORMANCE.md。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from nautilus_trader.model import OrderSide, Price, Quantity, StrategyId, TimeInForce, new_generic_spread_id
from nautilus_trader.trading import Strategy, StrategyConfig

from live import console, journal
from live.broker.board import JobRow, LegQ, leg_name, panel, tick_line
from live.broker.contracts import Subs, of_instrument, to_ib
from live.broker.node import IB_CLIENT
from live.core.plugin import Contract, Job, Order, Plugin

ET = console.ET
PREFETCH = timedelta(minutes=2)     # 开仓前多久取链、订阅报价（实测取链 + 报价到齐约 5 s）
RETRY = timedelta(seconds=1)        # chain 还缺输入 / 开仓时报价没到齐：隔这么久再看
ENTRY_GRACE = timedelta(seconds=60) # 开仓时刻报价没到齐最多再等这么久
READY = 0.9                         # 报价到齐的比例（个别深虚值可能一直没报价）
REPRICE = timedelta(seconds=5)      # 真单跟价的间隔
MAX_REJECTS = 2                     # 改单连续被拒几次就停止跟价
TERMINAL = ("OrderCanceled", "OrderRejected", "OrderDenied", "OrderExpired")


def _utc(t: datetime) -> datetime:
    return t.astimezone(timezone.utc)


class Executor(Strategy):
    def __new__(cls, *args, **kwargs):          # PyO3 的 Strategy.__new__ 只收 config，自己的参数在 __init__ 里接
        return super().__new__(cls)

    def __init__(self, plugin: Plugin, mode: str, every: timedelta = timedelta(seconds=1), allow_repeat: bool = False,
                 on_done=None, secs: timedelta | None = None):
        tag = plugin.name.upper()
        super().__init__(StrategyConfig(strategy_id=StrategyId.from_str(f"{tag}-001"), order_id_tag=tag))
        self.plugin, self.mode, self.every, self.allow_repeat, self.on_done = plugin, mode, every, allow_repeat, on_done
        self.secs = secs                    # --secs：覆盖每个 Job 的挂单期（till = at + secs）
        self.ids: dict[tuple, object] = {}  # Contract.key → InstrumentId
        self.pending, self.finished, self.alerts = 0, False, 0
        self.working: dict = {}             # 在挂的真单：client_order_id → 状态
        self.subs = Subs()                  # 报价订阅的引用计数
        self.watches: dict[str, dict] = {}  # dry 在看的单（插入顺序 = 表里的行序）
        self.board, self.tick_key = console.Board(), None

    # ---- 合约与报价（执行端唯一认 Nautilus / IB 的地方） ----
    def _load(self, contracts: list[Contract], then):
        """点名加载合约，加载完调 then(加载到的那些)。"""
        def done(rid):
            want = {c.key: c for c in contracts}
            for i in self.cache.instruments():
                c = of_instrument(i)
                if c is not None and c.key in want:
                    self.ids[c.key] = i.id
            then([c for c in contracts if c.key in self.ids])
        self.request_instruments(client_id=IB_CLIENT, params={"ib_contracts": json.dumps([to_ib(c) for c in contracts])},
                                 callback=done)

    def _iid(self, c: Contract):
        return self.ids.get(c.key)

    def _tick(self, c: Contract) -> LegQ:
        """读报价的唯一入口：没报价给空 LegQ（age = None）。"""
        iid = self._iid(c)
        q = self.cache.quote(iid) if iid is not None else None
        if q is None:
            return LegQ()
        return LegQ(float(q.bid_price), float(q.ask_price), max(self.clock.timestamp_ns() - q.ts_event, 0) / 1e9)

    def _quote(self, c: Contract):
        q = self._tick(c)
        return None if q.age is None else (q.bid, q.ask)

    def _leg_quotes(self, legs) -> tuple[list[LegQ], tuple, tuple]:
        qs = [self._tick(c) for c, _ in legs]
        return qs, tuple(q.bid for q in qs), tuple(q.ask for q in qs)

    def _positions(self) -> list[tuple[Contract, int]]:
        out = []
        for pos in self.cache.positions_open():
            c = of_instrument(self.cache.instrument(pos.instrument_id))
            if c is not None:
                out.append((c, int(pos.signed_qty)))
        return out

    def _subscribe(self, contracts):
        if new := self.subs.acquire(contracts):           # 引用计数，见 contracts.Subs
            self.subscribe_quotes([self._iid(c) for c in new], client_id=IB_CLIENT)

    def _unsubscribe(self, contracts):
        if gone := self.subs.release(contracts):
            self.unsubscribe_quotes([self._iid(c) for c in gone], client_id=IB_CLIENT)

    # ---- 1. 启动：排 Job ----
    def on_start(self):
        now = datetime.now(ET)
        journal.record("start", strategy=self.plugin.name, mode=self.mode)
        watch = self.plugin.watch()
        if watch:
            self._load(watch, lambda got: self._watched(watch, got))
        last, jobs = None, self.plugin.jobs(now, self.mode)
        console.job_width([j.name for j in jobs])
        for job in jobs:
            if self.secs is not None:
                job.till = job.at + ENTRY_GRACE + self.secs  # 先按最晚出单排收工；出单那刻再改成 now + secs（_decide）
            if self.mode != "dry" and not self.allow_repeat and journal.submitted_today(job.name):
                journal.record("skip", job=job.name, why="already submitted today")
                continue
            if job.at <= now:
                journal.record("skip", job=job.name, why="entry time passed")
                continue
            self.pending += 1
            job.ctx["_chain"] = None        # None = 还没加载完；[] = 加载完但一个都没有
            pre = max(job.prefetch or job.at - PREFETCH, now + timedelta(seconds=1))
            self.clock.set_time_alert(f"prefetch-{job.name}", _utc(pre), lambda e, j=job: self._prefetch(j))
            self.clock.set_time_alert(f"entry-{job.name}", _utc(job.at), lambda e, j=job: self._decide(j))
            last = max(last or job.till, job.till)
        if not self.pending:
            return self._done()
        self.clock.set_time_alert("done", _utc(last + timedelta(minutes=1)), lambda e: self._done())

    def _watched(self, want, got):
        miss = [c for c in want if c not in got]
        if miss:
            journal.record("error", why="watch contracts not loaded", missing=miss)
        self._subscribe(got)

    def _done(self):
        if self.finished:
            return
        self.finished = True
        self.board.close()
        journal.record("done")
        if self.on_done:
            self.on_done()

    def _finish(self):
        """一个 Job 走完（跳过、dry 期满、真单全部成交或终结）：都走完就收工，不等 done 时刻。"""
        self.pending -= 1
        if self.pending <= 0:
            self._done()

    def _skip(self, job: Job, why: str, **data):
        journal.record("skip", job=job.name, why=why, **data)
        self._finish()

    def _later(self, fn, *args):
        """RETRY 之后再调一次 fn(*args)；time alert 的名字不能重复，用计数区分。"""
        self.alerts += 1
        self.clock.set_time_alert(f"retry-{self.alerts}", _utc(datetime.now(ET) + RETRY), lambda e: fn(*args))

    # ---- 2. 取链 ----
    def _prefetch(self, job: Job):
        cs = self.plugin.chain(job, self._quote)
        if cs is None:
            if datetime.now(ET) < job.at:
                self._later(self._prefetch, job)
            else:
                job.ctx["_chain"] = []
                journal.record("error", job=job.name, why="chain inputs not ready by entry time")
            return
        self._load(cs, lambda got: self._chain_loaded(job, got))

    def _chain_loaded(self, job: Job, got):
        job.ctx["_chain"] = got
        journal.record("chain", job=job.name, n=len(got))
        self._subscribe(got)

    # ---- 3. 到点快照 → 目标单 ----
    def _decide(self, job: Job):
        chain = job.ctx["_chain"]
        if chain == []:
            return self._skip(job, "no contracts loaded")
        quoted = sum(self._quote(c) is not None for c in chain or ())
        if (chain is None or quoted < READY * len(chain)) and datetime.now(ET) < job.at + ENTRY_GRACE:
            if not job.ctx.get("_late"):
                job.ctx["_late"] = True
                if chain is None:
                    journal.record("wait", job=job.name, why="chain not loaded yet at entry time")
                else:
                    journal.record("wait", job=job.name, why="quotes not ready at entry time", n=len(chain), quoted=quoted)
            return self._later(self._decide, job)
        if chain is None:
            return self._skip(job, "chain not loaded at entry time")
        o = self.plugin.decide(job, {c: self._quote(c) or (0.0, 0.0) for c in chain}, self._positions())
        legs = {c.key for c, _ in o.legs} if o else set()
        self._unsubscribe([c for c in chain if c.key not in legs])
        if o is None:
            return self._finish()
        if any(self._iid(c) is None for c, _ in o.legs):
            return self._skip(job, "leg not loaded", legs=[c for c, _ in o.legs])
        job.ctx["_order"] = o
        if self.secs is not None:
            job.till = datetime.now(ET) + self.secs          # --secs 从真正出单那一刻算（开仓时刻报价没到齐会晚出）
        if self.mode == "dry":
            return self._watch(job, o)
        if len(o.legs) == 1:
            return self._submit(job, o, self._iid(o.legs[0][0]))
        # 买的腿在前（与启动对账时按 IB 组合单建的价差 ID 一致）
        spread = new_generic_spread_id([(self._iid(c), r) for c, r in sorted(o.legs, key=lambda x: -x[1])])
        self.request_instrument(spread, client_id=IB_CLIENT, callback=lambda rid: self._submit(job, o, spread))

    # ---- 4. 挂单期：dry 打印；paper / live 下单、跟价、到期撤单 ----
    def _watch(self, job: Job, o: Order):
        """dry：登记到报价面板（broker/board.py），所有在看的单共用一个定时器、一张面板。"""
        t0 = job.t0 or datetime.now(ET)
        prec = [self.cache.instrument(self._iid(c)).price_precision for c, _ in o.legs]
        head = o.head or "  ".join(f"{r:+d} {leg_name(c)}" for c, r in o.legs)
        console.event(job.name, "open", f"{head}, until {job.till:%H:%M:%S}")
        self.watches[job.name] = {"job": job, "o": o, "t0": t0, "row": JobRow(job.name, o.legs, prec, o.qty)}
        if len(self.watches) == 1:
            self.clock.set_timer("tape", self.every, callback=lambda e: self._print_tape())
        self.clock.set_time_alert(f"watch-end-{job.name}", _utc(job.till), lambda e: self._unwatch(job))

    def _print_tape(self):
        """终端：每秒原地刷新底部面板（LEFT 要走）；不是终端：腿价或理想价有变化才逐单写一行 tick。"""
        now = datetime.now(ET)
        rows, key = [], []
        for w in self.watches.values():
            job, o = w["job"], w["o"]
            qs, bid, ask = self._leg_quotes(o.legs)
            lim = o.limit(bid, ask, (now - w["t0"]) / (job.till - w["t0"]))
            rows.append((w, qs, lim))
            key.append((job.name, bid, ask, lim))
        tty = console.console.is_terminal
        if not rows or (not tty and key == self.tick_key):
            return
        self.tick_key = key
        cells = [(w["row"].cells(w["job"].till - now, qs, lim), w["o"].note(lim) if w["o"].note and lim is not None else "")
                 for w, qs, lim in rows]
        if tty:
            return self.board.show(panel(cells))
        for c, note in cells:
            console.console.print(tick_line(now, c, note, console.job_width()))

    def _unwatch(self, job: Job):
        w = self.watches.pop(job.name)
        if not self.watches:
            self.clock.cancel_timer("tape")
            self.board.close()
        self._unsubscribe([c for c, _ in w["o"].legs])
        console.event(job.name, "close", w["row"].summary_text())
        journal.record("dry", echo=False, job=job.name, **w["row"].summary())
        self._finish()

    def _price(self, iid, single: bool, px: float):
        return self.cache.instrument(iid).make_price(abs(px)) if single else Price(px, 2)

    def _submit(self, job: Job, o: Order, iid):
        inst = self.cache.instrument(iid)
        if inst is None:
            return self._skip(job, "order instrument not loaded", instrument=str(iid))
        single = len(o.legs) == 1
        side = OrderSide.SELL if single and o.legs[0][1] < 0 else OrderSide.BUY      # 单腿卖：净价为负，挂其绝对值
        _, bid, ask = self._leg_quotes(o.legs)
        px = o.limit(bid, ask, 0.0)
        px = o.start if px is None else px
        if px is None:
            return self._skip(job, "no limit price")
        # IB 不收 GTD 的组合单（paper 实测回 inactive、无错误码）：挂 DAY 单，到 till 由执行端撤
        order = self.order_factory.limit(iid, side, Quantity.from_int(o.qty), self._price(iid, single, px),
                                         time_in_force=TimeInForce.DAY, tags=[job.name])
        coid = order.client_order_id
        journal.record("submit", job=job.name, instrument=str(iid), qty=o.qty, limit=px, start=o.start,
                       till=job.till, client_order_id=str(coid))
        self.working[coid] = {"qty": o.qty, "filled": 0, "live": px, "busy": True, "rejects": 0, "o": o, "iid": iid,
                              "single": single, "t0": job.t0 or datetime.now(ET), "till": job.till}
        self.submit_order(order, client_id=IB_CLIENT)
        self.clock.set_timer(f"work-{coid}", REPRICE, callback=lambda e: self._work(coid))
        self.clock.set_time_alert(f"cancel-{coid}", _utc(job.till), lambda e: self._expire(coid))

    def _work(self, coid):
        """每 REPRICE 按两腿此刻报价重算限价（Order.limit），与 IB 已确认的价不同就改单；上一次改单没回音前不再改，
        连续被拒 MAX_REJECTS 次就停止跟价（原价挂到期满）。"""
        w = self.working.get(coid)
        if w is None or w["busy"] or w["rejects"] >= MAX_REJECTS:
            return
        frac = (datetime.now(ET) - w["t0"]) / (w["till"] - w["t0"])
        _, bid, ask = self._leg_quotes(w["o"].legs)
        px = w["o"].limit(bid, ask, frac)
        if px is None or px == w["live"]:
            return
        journal.record("reprice", client_order_id=str(coid), frac=round(frac, 3), old=w["live"], new=px, bid=bid, ask=ask)
        w["busy"] = True
        self.modify_order(coid, price=self._price(w["iid"], w["single"], px), client_id=IB_CLIENT)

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
                w["live"], w["rejects"] = float(e.price) * (-1 if w["single"] and w["o"].legs[0][1] < 0 else 1), 0
        elif name == "OrderModifyRejected":        # 中文界面的网关会拒改单（deltaNeutralOrderType 回传成中文），见 PERFORMANCE.md
            w["busy"], w["rejects"] = False, w["rejects"] + 1
        elif name == "OrderFilled":
            w["filled"] += int(e.last_qty)
        if w["filled"] >= w["qty"] or name in TERMINAL:
            del self.working[coid]
            self.clock.cancel_timer(f"work-{coid}")
            self._finish()
