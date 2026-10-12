"""同跌情景（压力测试）：每个指定星期几的收盘，在场仓位在"标的同跌 x%"时的到期内在价值合计 ÷ 前一日权益，取最坏值。
不抵扣已收权利金（与旧口径一致）。SPY / SPXW 用 SPY 跌幅，其余（IWM、RUTW）用 IWM 跌幅；同跌情景两者相同。"""
from __future__ import annotations

import re
from datetime import date

from scripts import spec
from scripts.engine.contract import Leg, OptionContract, combo_payoff
from scripts.engine.market import Market

_LEG = re.compile(r"([+-]\d+)([A-Z]+)(\d{6})([PC])([\d.]+)")


def parse_legs(s: str):
    out = []
    for r, u, ymd, right, k in _LEG.findall(s):
        e = date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:]))
        out.append(Leg(OptionContract(u, e, float(k), right), int(r)))
    return tuple(out)


def same_drop(result, close, drops=None, weekdays=(0, 3, 4), window=None) -> dict:
    """close(ticker, day) → 收盘价。返回 {跌幅: 最坏值（负数 = 亏掉权益的比例）}。"""
    drops = drops or tuple(sorted({a for a, _ in spec.STRESS_DROPS}))
    eq = result.equity
    if window is not None:
        eq = eq.filter((eq["date"] >= window[0]) & (eq["date"] <= window[1]))
    prev = dict(zip(result.equity["date"].to_list(), [result.capital] + result.equity["equity"].to_list()[:-1]))
    tr = [(t["opened"].date(), t["closed"].date(), t["qty"], parse_legs(t["legs"])) for t in result.trades.iter_rows(named=True)]
    worst = {d: 0.0 for d in drops}
    for day in eq["date"].to_list():
        if day.weekday() not in weekdays:
            continue
        live = [(q, legs) for o, c, q, legs in tr if o <= day < c]
        if not live:
            continue
        for x in drops:
            loss = 0.0
            for q, legs in live:
                u = legs[0].contract.underlying
                px = close(Market.settle_ticker(u), day)
                if px is None:
                    continue
                loss += q * combo_payoff(legs, px * (1 - x))
            worst[x] = min(worst[x], loss / prev[day])
    return worst
