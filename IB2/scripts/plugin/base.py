"""策略插件协议。框架只回调、成交、记账；开什么、几点开、开多少、何时平都在插件里。
  needs()      标的 → market.Need（EOD 链的最长到期天数、要的分钟快照时刻）
  tickers()    另要的日线（如 ^VIX、^VIX3M）
  times(day)   当天要被回调的时刻（美东）；spec.MARKET_CLOSE 表示收盘后、用 EOD 盘口
  on_time(bt)  在 bt.now 下决策：bt.view 取数（不能看未来），bt.submit / bt.close 下单，bt.book 看持仓与权益
  fallback_eod 下单时刻没有分钟报价时，是否退回当天 EOD 盘口成交（框架打标记）"""
from __future__ import annotations

from datetime import date, time


class Strategy:
    name: str = ""
    fallback_eod: bool = False
    params: dict = {}

    def needs(self) -> dict:
        return {}

    def tickers(self) -> tuple[str, ...]:
        return ()

    def times(self, day: date) -> tuple[time, ...]:
        return ()

    def on_time(self, bt) -> None:
        raise NotImplementedError

    def reset(self) -> None:
        """每次回测开始前调用，清掉跨次运行的状态。"""
