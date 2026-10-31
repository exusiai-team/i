"""core.Contract 与 IB 合约字典互译（执行端私有；策略不认 IB 格式）。
Nautilus 加载出的 IB 合约在 instrument.info["contract"]：期权 right 回 "Put" / "Call"，到期 lastTradeDateOrContractMonth 是 YYYYMMDD，
非期权 strike 回 0.0（2026-10-31 paper 网关实测）。"""
from __future__ import annotations

from datetime import datetime

from live.core.plugin import Contract

WITH_STRIKE = {"OPT", "FOP"}


def to_ib(c: Contract) -> dict:
    d = {"secType": c.sec, "symbol": c.symbol, "exchange": c.exchange, "currency": c.currency}
    if c.primary:
        d["primaryExchange"] = c.primary
    if c.trading_class:
        d["tradingClass"] = c.trading_class
    if c.expiry:
        d["lastTradeDateOrContractMonth"] = c.expiry.strftime("%Y%m%d")
    if c.strike is not None:
        d["strike"] = float(c.strike)
    if c.right:
        d["right"] = c.right
    return d


def from_ib(d: dict) -> Contract:
    sec = d.get("secType", "")
    exp = str(d.get("lastTradeDateOrContractMonth") or "")
    return Contract(sec, d.get("symbol", ""), d.get("exchange") or "SMART", d.get("currency") or "USD",
                    expiry=datetime.strptime(exp[:8], "%Y%m%d").date() if len(exp) >= 8 else None,
                    strike=float(d["strike"]) if sec in WITH_STRIKE and d.get("strike") is not None else None,
                    right=str(d["right"])[0].upper() if d.get("right") else None,
                    trading_class=d.get("tradingClass") or None)


class Subs:
    """报价订阅的引用计数：几个 Job 共用一条腿时，一个 Job 退订不能断了别人的报价（2026-10-31 演练里 skip 退订 ETH，
    stagger / pick 的 ETH 报价因此冻住 20 秒）。acquire / release 返回真正要向券商订 / 退的那些。"""

    def __init__(self):
        self.n: dict = {}

    def acquire(self, items) -> list:
        out = []
        for x in items:
            self.n[x.key] = self.n.get(x.key, 0) + 1
            if self.n[x.key] == 1:
                out.append(x)
        return out

    def release(self, items) -> list:
        out = []
        for x in items:
            if self.n.get(x.key, 0) > 0:
                self.n[x.key] -= 1
                if self.n[x.key] == 0:
                    out.append(x)
        return out


def of_instrument(i) -> Contract | None:
    """Nautilus instrument → Contract；不是从 IB 合约加载的（如本地建的价差）返回 None。"""
    info = getattr(i, "info", None)
    d = info.get("contract") if isinstance(info, dict) else None
    return from_ib(d) if isinstance(d, dict) else None
