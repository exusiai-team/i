"""任意两个标的的看价插件（只许 dry）：不用期权、不等开仓时刻，几秒后出一张"卖第一条、买第二条"的价差单，
挂单期内每秒按两腿报价打理想挂单价。用来随时（周末用 7×24 的加密货币）确认网关有行情、执行端的 dry 打印正常。

    uv run python -m live.main --strategy pair                                          # 默认 BTC / ETH（PAXOS）
    uv run python -m live.main --strategy pair --legs AAPL:STK:SMART MSFT:STK:SMART --secs 120

理想价见 common.ramp_order；价位不像期权，只看报价在动、打印节奏对不对。"""
from __future__ import annotations

from datetime import timedelta

from live.core.plugin import Contract, Job, Plugin
from live.strategies.common import parse, ramp_order

DELAY = timedelta(seconds=3)            # 订阅后多久出单（等第一笔报价）


class Pair(Plugin):
    name = "pair"
    modes = ("dry",)

    @staticmethod
    def add_args(ap):
        ap.add_argument("--legs", nargs=2, default=["BTC:CRYPTO:PAXOS", "ETH:CRYPTO:PAXOS"], metavar="SYM:SECTYPE:EXCH",
                        help="第一条卖、第二条买")
        ap.add_argument("--secs", type=float, default=60, help="挂单期长度（秒）")

    @classmethod
    def from_args(cls, a):
        return cls([parse(x) for x in a.legs], a.secs)

    def __init__(self, legs: list[Contract], secs: float = 60):
        self.legs, self.secs = legs, secs

    def jobs(self, now, mode):
        at = now + DELAY
        return [Job("pair", at, at + timedelta(seconds=self.secs), prefetch=now)]

    def chain(self, job, quote):
        return list(self.legs)

    def decide(self, job, quotes, positions):
        a, b = self.legs
        return ramp_order([(a, -1), (b, +1)], head=f"卖 {a.symbol} / 买 {b.symbol}（只看价）")
