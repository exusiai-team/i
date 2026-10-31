"""IWMW 开仓插件（默认 IWMWG60）：启动算门槛 → 开仓前按 IWM 现价点名要到期 E 的期权 → 开仓时刻按快照出目标单。
只说"看什么、何时出、出什么单"，取链、报价、下单、跟价、撤单由执行端做（live/core/plugin.py 的约定）。信号全在 live/signal/iwmw.py。

  1. jobs：当天该开的流各一个 Job。门槛只依赖前一交易日的日线，启动时就算，日线缺失也在启动时暴露，不拖到开仓时刻。
     开仓时刻 IWM 13:30 美东（--at 改，--stream 不给 --at = 20 秒后）；挂单到 LIMIT_TILL 的下一分钟（paper / live 试单 stream 只挂 1 分钟）。
     dry 启动晚了、开仓时刻已过但挂单期未完：20 秒后按此刻报价补出目标单，挂单期进度仍从开仓时刻算。
  2. chain：put 覆盖 [0.92, 1.02] × 现价、call 覆盖 [0.98, 1.02] × 现价（平价远期要两边）。
  3. decide：iwmw.plan 选腿、定张数、限价；整份输入与结果写进流水。跟价与 dry 理想价同一条 iwmw.work_limit。"""
from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from scripts import spec

from live import console, journal
from live.core.plugin import Contract, Job, Order, Plugin
from live.signal import inputs, iwmw

ET = console.ET
UNDERLYING = Contract("STK", "IWM", primary="ARCA")
PUT_BAND, CALL_BAND = (0.92, 1.02), (0.98, 1.02)
STREAM_DELAY = timedelta(seconds=20)    # 给了 --stream 没给 --at：多久后开仓；dry 启动晚了也按这个延迟补出


class IWMW(Plugin):
    name = "iwmw"

    @staticmethod
    def add_args(ap):
        ap.add_argument("--variant", default=iwmw.DEFAULT_VARIANT)
        ap.add_argument("--equity", type=float, default=spec.CAPITAL, help="定仓用的权益（默认口径 L 的 $25k）")
        ap.add_argument("--stream", help="只走这条流、不看星期几（试单 / 试看）；不给 --at 就 20 秒后开仓")
        ap.add_argument("--at", type=time.fromisoformat, help="今天的开仓时刻改成这个美东时刻（HH:MM:SS）")
        ap.add_argument("--qty", type=int, help="张数上限（不给 = 按策略定仓）")

    @classmethod
    def from_args(cls, a):
        return cls(a.equity, a.variant, a.stream, a.at, a.qty)

    def __init__(self, equity: float = spec.CAPITAL, variant: str = iwmw.DEFAULT_VARIANT, stream: str | None = None,
                 at: time | None = None, qty: int | None = None):
        self.equity, self.variant, self.stream, self.at, self.qty_cap = equity, variant, stream, at, qty
        self.tier = iwmw.tier_of(variant)

    def watch(self):
        return [UNDERLYING]

    # ---- 1. 今天要走的流 ----
    def jobs(self, now: datetime, mode: str) -> list[Job]:
        self.today = today = now.date()
        years = {today.year} | ({today.year + 1} if today.month == 12 else set())
        self.holidays = inputs.holidays(*years)
        self.prev = iwmw.prev_trading_day(today, self.holidays)
        todo = [s for s in iwmw.streams_of(self.tier)
                if s.name == self.stream or (self.stream is None and s.weekday == today.weekday())]
        journal.record("streams", variant=self.variant, equity=self.equity, stream=self.stream, at=self.at,
                       qty_cap=self.qty_cap, streams=[s.name for s in todo])
        if today in self.holidays or today.weekday() >= 5:
            return []
        out = []
        for s in todo:
            ctx = self._gate(s)
            if ctx is None:
                continue
            at = now + STREAM_DELAY if self.stream and self.at is None else \
                datetime.combine(today, self.at or iwmw.entry_time(s), ET)
            till = datetime.combine(today, iwmw.LIMIT_TILL[s.sym], ET)
            t0 = None
            if at <= now and mode == "dry" and self.at is None and now < till:
                t0, at = at, now + STREAM_DELAY
                console.event(s.name, "late", f"开仓时刻 {t0:%H:%M} 已过，挂单期到 {till:%H:%M} 美东，"
                                              f"{STREAM_DELAY.seconds} 秒后按此刻报价补出目标单")
            elif self.stream and mode != "dry":
                till = at                                       # paper / live 试单只挂 1 分钟
            elif mode == "dry":                                 # dry 改了时刻也给整段挂单期
                till = max(till, at + (till - datetime.combine(today, iwmw.entry_time(s), ET)))
            out.append(Job(s.name, at, max(till, at) + timedelta(minutes=1), t0=t0, ctx=ctx))
        return out

    def _gate(self, s) -> dict | None:
        E = iwmw.expiry(s, self.today, self.holidays)
        if E is None:
            journal.record("skip", stream=s.name, why="holiday inside holding period")
            return None
        rv = inputs.gate_rv(self.tier.rv_gate[0], self.prev) if self.tier.rv_gate and s.weekday == 4 else None
        vix, vix3m = inputs.close_on("^VIX", self.prev), inputs.close_on("^VIX3M", self.prev)
        ok = iwmw.gate(s, self.tier, self.today, E, rv, vix, vix3m)
        journal.record("gate", stream=s.name, E=E, prev=self.prev, rv=rv, vix=vix, vix3m=vix3m, ok=ok)
        return {"s": s, "E": E, "rate": inputs.rate(self.prev)} if ok else None

    # ---- 2. 要哪些期权 ----
    def chain(self, job, quote):
        s, E = job.ctx["s"], job.ctx["E"]
        q = quote(UNDERLYING)
        if q is None or not (q[0] > 0 and q[1] > 0):
            if not job.ctx.get("waiting"):
                job.ctx["waiting"] = True
                journal.record("wait", stream=s.name, why="no IWM quote yet")
            return None
        job.ctx["spot"] = spot = (q[0] + q[1]) / 2
        want = [(k, "P") for k in range(math.floor(spot * PUT_BAND[0]), math.ceil(spot * PUT_BAND[1]) + 1)]
        want += [(k, "C") for k in range(math.floor(spot * CALL_BAND[0]), math.ceil(spot * CALL_BAND[1]) + 1)]
        journal.record("prefetch", stream=s.name, spot=spot, n=len(want))
        return [Contract("OPT", "IWM", expiry=E, strike=float(k), right=r, trading_class="IWM") for k, r in want]

    # ---- 3. 快照 → 目标单 ----
    def decide(self, job, quotes, positions):
        s, E = job.ctx["s"], job.ctx["E"]
        rows = sorted((c.strike, c.right, q) for c, q in quotes.items())
        K, call = [k for k, _, _ in rows], [r == "C" for _, r, _ in rows]
        bid, ask = [q[0] for _, _, q in rows], [q[1] for _, _, q in rows]
        held = [(c.expiry, c.strike, c.right, q) for c, q in positions
                if c.sec == "OPT" and c.expiry is not None and c.expiry > self.today]
        book, inplay = iwmw.book_terms(held)
        p = iwmw.plan(s, self.tier, datetime.now(ET), E, K, call, bid, ask, job.ctx["rate"], self.equity, book, inplay)
        if p.ok and self.qty_cap is not None and p.qty > self.qty_cap:
            p.caps["manual"] = p.qty = self.qty_cap
        journal.record("plan", stream=s.name, plan=p, spot=job.ctx.get("spot"), rate=job.ctx["rate"], equity=self.equity,
                       held=held, inplay=inplay, chain={"K": K, "call": call, "bid": bid, "ask": ask})
        if not p.ok:
            console.event(s.name, "skip", f"今天不开：{p.why}")
            return None
        put = {c.strike: c for c in quotes if c.right == "P"}
        return Order(legs=[(put[p.short], -1), (put[p.long], +1)], qty=p.qty,
                     limit=lambda b, a, f: iwmw.work_limit(p, b, a, f),
                     note=lambda lim: _note(p, lim), start=p.limit,
                     head=f"到期 {p.E} 卖 {p.short:g}P / 买 {p.long:g}P × {p.qty} 组，下单时对手价 {p.net:+.2f}，"
                          f"权利金底线 {iwmw.credit_floor(p):+.2f}（{iwmw.CREDIT_FLOOR:g} × 对手价）")


def _note(p: iwmw.Plan, lim: float) -> str:
    """报价行备注（ASCII）：按理想价全部成交共收多少钱；夹在权利金底线上时标 FLOOR。"""
    floor = " FLOOR" if lim == iwmw.credit_floor(p) else ""
    return f"x {p.qty} = credit ${-lim * p.qty * 100:,.0f}{floor}"
