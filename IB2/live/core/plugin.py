"""策略插件与执行端之间的唯一约定。不 import Nautilus、不认 IB 的合约字典：策略只说"要看哪些合约、何时出单、出什么单"，
取链、订阅报价、dry 打印、下单、跟价、撤单都归执行端。换执行端只需实现同样的调用顺序，策略不动。

执行端对每个 Job 的调用顺序：
  1. 启动：Plugin.watch() 里的合约一直订阅（如标的现价）；Plugin.jobs(now, mode) 排出今天要走的 Job。
  2. Job.prefetch 起每秒调 Plugin.chain(job, quote)，直到它返回合约清单（None = 还缺输入，到 Job.at 仍是 None 就放弃）；
     执行端加载这些合约并订阅报价。
  3. Job.at 取报价快照调 Plugin.decide(job, quotes, positions) 得 Order（None = 不开，原因由策略自己记流水）。
  4. dry：挂单期每 every 按各腿最新报价调 Order.limit，报价或理想价变了才打一行（行情由执行端统一打，Order.note 补一列）；
     paper / live：按 Order.limit(…, 0) 起挂，每 REPRICE 用 Order.limit 跟价，到 Job.till 撤掉未成交部分。
  5. 全部 Job 走完、节点停下后调 Plugin.finish()，它的返回值就是进程退出码。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

Quote = tuple[float, float]             # (bid, ask)；缺报价的一边给 0.0
Legs = tuple[float, ...]                # 按 Order.legs 顺序排的一边报价


@dataclass(frozen=True)
class Contract:
    """与券商无关的合约描述；执行端负责翻成自己的合约格式、并把加载出来的合约按 key 对回来。"""
    sec: str                            # STK / OPT / CRYPTO / CASH / FUT …
    symbol: str
    exchange: str = "SMART"
    currency: str = "USD"
    expiry: date | None = None          # 期权、期货
    strike: float | None = None         # 期权
    right: str | None = None            # "P" / "C"
    trading_class: str | None = None
    primary: str | None = None          # 主交易所（SMART 路由的股票要它消歧）

    @property
    def key(self) -> tuple:
        return (self.sec, self.symbol, self.currency, self.expiry,
                None if self.strike is None else float(self.strike), self.right)


@dataclass
class Job:
    """今天要走的一单。时刻都是带时区的 datetime。"""
    name: str                           # 同一天 paper / live 同名 Job 只下一次（流水里已有 submit 就跳过）
    at: datetime                        # 取快照出目标单
    till: datetime                      # 挂单到此刻（dry 打印到此刻；真单此刻撤掉未成交部分）
    prefetch: datetime | None = None    # 何时开始调 chain（None = 执行端按 at 往前推）
    t0: datetime | None = None          # 挂单期进度（frac）的起点（None = 出单那一刻）
    ctx: dict = field(default_factory=dict)   # 策略自己的状态，执行端不碰


@dataclass
class Order:
    """目标单：按 legs 的比例买入 qty 组（比例 +买 −卖；净价为负 = 收钱）。"""
    legs: list[tuple[Contract, int]]
    qty: int
    limit: Callable[[Legs, Legs, float], float | None]      # (bid, ask, frac 挂单期进度 0–1) → 净限价；缺报价 None
    note: Callable[[float], str] | None = None              # dry 报价板末列的备注：理想价 → 策略自己的话（如总权利金、是否触底线）
    head: str = ""                                           # 一句话说明这张单（执行端在前面加 Job 名、在后面加挂单期）
    start: float | None = None                               # limit(…, 0) 给不出时的起挂价


class Plugin:
    """策略插件基类。子类实现 jobs / chain / decide；add_args / from_args 让入口按名字装配。"""
    name = ""
    modes = ("dry", "paper", "live")    # 允许的运行模式

    @staticmethod
    def add_args(ap) -> None:
        pass

    @classmethod
    def from_args(cls, a) -> "Plugin":
        return cls()

    def watch(self) -> list[Contract]:
        return []

    def jobs(self, now: datetime, mode: str) -> list[Job]:
        raise NotImplementedError

    def chain(self, job: Job, quote: Callable[[Contract], Quote | None]) -> list[Contract] | None:
        raise NotImplementedError

    def decide(self, job: Job, quotes: dict[Contract, Quote], positions: list[tuple[Contract, int]]) -> Order | None:
        raise NotImplementedError

    def finish(self) -> int:
        """执行端收工后调一次，返回进程退出码（0 = 正常）；演练类插件在这里自检。"""
        return 0
