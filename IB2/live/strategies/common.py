"""几个插件共用的小工具（只依赖 core）：命令行的合约写法、看价单。插件之间不互相 import，共用的放这里。"""
from __future__ import annotations

import math

from live.core.plugin import Contract, Order

K_END = 0.75


def parse(leg: str) -> Contract:
    """符号:证券类型:交易所；外汇写 EURUSD:CASH:IDEALPRO。"""
    sym, sec, exch = leg.split(":")
    if sec == "CASH":
        return Contract(sec, sym[:3], exch, currency=sym[3:])
    return Contract(sec, sym, exch)


def ramp_order(legs: list[tuple[Contract, int]], qty: int = 1, head: str = "") -> Order:
    """任意腿的看价单：理想价 = 中间价 + k × (对手价 − 中间价)，k 随挂单期从 0 线性走到 K_END，按 0.01 向少收的方向取整。"""
    ratios = [r for _, r in legs]

    def limit(bid, ask, frac):
        if not all(x > 0 for x in bid + ask):
            return None
        nat = sum(r * (a if r > 0 else b) for r, b, a in zip(ratios, bid, ask))
        mid = sum(r * (b + a) / 2 for r, b, a in zip(ratios, bid, ask))
        return math.ceil(round((mid + K_END * min(max(frac, 0.0), 1.0) * (nat - mid)) * 100, 6)) / 100

    return Order(legs=list(legs), qty=qty, limit=limit, head=head)
