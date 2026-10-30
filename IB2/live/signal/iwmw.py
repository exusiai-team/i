"""IWMW 系（默认 IWMWG60）开仓信号：输入此刻的链、日线门槛值与账户，输出目标单（行权价、张数、限价）。不碰 Nautilus，可单测。

逐步对应 scripts/plugin/weekday.py@e3b0849 的 WeekdaySpreads._open（到期日 → 门槛 → 选腿 → 定张数 → 限价）；
用到的机制函数直接 import 回测的同一份（单向依赖，README 二.3），档位参数取 strategy/iwmw.py 的 VARIANTS。
与回测的差别（决策留档里都记了输入，回测成熟后逐条重放）：
  - 尾部情景的参考价：用到期 E 那组链的平价远期（回测用该分钟最近到期那组的）；两者只差到期间的持有成本；
  - 权益：用下单时给的权益（run.py --equity，默认 spec.CAPITAL），回测用上一交易日收盘权益；
  - 在场亏损：账上期权腿按 put 价差的到期内在价值最坏值算，不扣开仓收的权利金（比回测保守）。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np

from scripts import spec
from scripts.engine.contract import Leg, OptionContract, combo_payoff, max_loss
from scripts.engine.fill import executable_net
from scripts.plugin.weekday import (ANCHOR, ENTRY, LIMIT_TILL, STREAMS, TAIL_WEEKDAYS, Stream, Tier, cap_table,
                                    entry_limit, gate_ok, legs_of, listed_ok, normal_gap, pick_strikes, put_greeks,
                                    rv_gate_ok, tail_qty)
from strategy.iwmw import VARIANTS

DEFAULT_VARIANT = "IWMWG60"


def streams_of(tier: Tier) -> list[Stream]:
    """这一档的流（额度顺序 = Tier.weights 列出顺序）；live 只做 IWM。"""
    out = [STREAMS[n] for n in tier.weights]
    if any(s.sym != ANCHOR for s in out):
        raise ValueError("live 只支持只做 IWM 的档")
    return out


def trading_days(a: date, n: int, holidays: frozenset) -> list[date]:
    """a 之后（不含）的 n 个交易日：跳过周末与全天休市。"""
    out, d = [], a
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
    return out


def prev_trading_day(a: date, holidays: frozenset) -> date:
    d = a - timedelta(days=1)
    while d.weekday() >= 5 or d in holidays:
        d -= timedelta(days=1)
    return d


def expiry(s: Stream, today: date, holidays: frozenset) -> date | None:
    """= WeekdaySpreads._E：开仓后第 h 个交易日；中间夹休市（跨度 > normal_gap）不开。"""
    E = trading_days(today, s.h, holidays)[-1]
    return E if (E - today).days <= normal_gap(s.weekday, s.h) else None


def gate(s: Stream, tier: Tier, today: date, E: date, rv: float | None, vix: float | None, vix3m: float | None) -> bool:
    """= _open 里的门槛：周五流按 IWM n 日已实现波动（Tier.rv_gate），其余照查 VIX / 期限结构 / FOMC。"""
    ok = rv_gate_ok(s, tier, rv)
    return gate_ok(s, today, E, vix, vix3m, tier.ts) if ok is None else ok


def book_terms(positions) -> tuple[list, float]:
    """账上期权腿 → (tail_qty 的 book, 在场亏损)。positions = [(到期, 行权价, "P"/"C", 带符号张数)]，只取未到期的。
    每条腿单独作一"组"（腿的比例带符号、组数 = |张数|），到期内在价值逐腿相加与按组相加相同。"""
    book = [((Leg(OptionContract(ANCHOR, e, k, r), 1 if q > 0 else -1),), abs(q)) for e, k, r, q in positions if q]
    if not book:
        return [], 0.0
    pts = [0.0] + [lg[0].contract.strike for lg, _ in book]
    worst = min(sum(q * combo_payoff(lg, x) for lg, q in book) for x in pts)
    return book, max(-worst, 0.0)


@dataclass
class Plan:
    stream: str
    ok: bool
    stream_sym: str = ANCHOR
    why: str = ""
    E: date | None = None
    short: float | None = None
    long: float | None = None
    net: float | None = None              # 对手价净价（收为负）
    limit: float | None = None            # 限价净价（收为负），= entry_limit
    qty: int = 0
    risk: float | None = None             # 每组最大亏损（美元）
    caps: dict = field(default_factory=dict)   # 各道上限：weight / inplay / tail
    forward: float | None = None
    good_till: time | None = None


def plan(s: Stream, tier: Tier, now: datetime, E: date, K, call, bid, ask, rate: float, equity: float,
         book: list, inplay: float) -> Plan:
    """此刻（美东 now）为流 s 出目标单。K / call / bid / ask 是到期 E 那组链的列（行序任意，bid / ask 缺报价给 0）。"""
    p = Plan(s.name, False, s.sym, E=E, good_till=LIMIT_TILL[s.sym])
    if not listed_ok(s.sym, E, tier.listed):
        p.why = "not listed"
        return p
    T = max((datetime.combine(E, spec.MARKET_CLOSE, now.tzinfo) - now).total_seconds(), 60) / 86400 / 365
    order = np.argsort(np.asarray(K, float), kind="stable")
    K, call, bid, ask = (np.asarray(x)[order] for x in (K, call, bid, ask))
    g = put_greeks(K.astype(float), call.astype(bool), bid.astype(float), ask.astype(float), T, math.exp(-rate * T))
    if g is None:
        p.why = "no forward"
        return p
    p.forward = float(g[4])
    ks = pick_strikes(g, s.delta, s.width)                      # IWM 的 k ≡ 1（Tier.adapt），宽度不换算
    if ks is None:
        p.why = "no strikes"
        return p
    p.short, p.long = ks
    Kp, b, a = g[0], g[1], g[2]
    j = [np.flatnonzero(Kp == k)[-1] for k in ks]
    legs = legs_of(s.sym, E, *ks)
    net = float(executable_net(legs, b[j], a[j]))
    if not np.isfinite(net) or net >= 0:
        p.why = "no credit"
        return p
    p.net = net
    p.risk = risk = max_loss(legs, net)
    w = tier.weights[s.name]
    p.caps["weight"] = math.floor(w * equity / risk + 1e-9)     # Tier.vol 不设：波动倍数 = 1
    p.caps["inplay"] = math.floor((spec.MAX_INPLAY * equity - inplay) / risk + 1e-9)
    if tier.cap_c is not None and now.weekday() in TAIL_WEEKDAYS:
        cap = tail_qty(legs, {s.sym: p.forward}, book, tier.scen, cap_table(tier.cap_c, tier.scen), equity)
        if cap is not None:
            p.caps["tail"] = cap
    p.qty = min(p.caps.values())
    k, chase = tier.entry
    if chase:
        raise ValueError("live 不做 chase 补单")
    p.limit = entry_limit(legs, b[j], a[j], k)
    if p.qty < 1:
        p.why = "qty < 1"
        return p
    if p.limit is None:
        p.why = "no limit"
        return p
    p.ok = True
    return p


WORK_K = ((0.0, 0.0), (0.5, 0.5), (1.0, 0.75))   # 挂单期进度 → k（entry_limit 的 k：0 = 中间价，1 = 对手价），分段线性
CREDIT_FLOOR = 0.85                               # 改价收的权利金不低于下单时对手价权利金的这个比例


def work_k(frac: float) -> float:
    """挂单期用掉 frac（0–1）时的 k：从中间价起挂，一半时到回测的 0.5，期满前到 0.75。"""
    frac = min(max(frac, 0.0), 1.0)
    for (x0, k0), (x1, k1) in zip(WORK_K, WORK_K[1:]):
        if frac <= x1:
            return k0 + (k1 - k0) * (frac - x0) / (x1 - x0)
    return WORK_K[-1][1]


def work_limit(p: Plan, bid, ask, frac: float) -> float | None:
    """挂单期内按两腿此刻的报价（bid / ask 按 (短腿, 长腿)）重算限价：entry_limit(k = work_k(frac))，
    再夹在权利金底线上（收 ≥ CREDIT_FLOOR × 下单时对手价权利金，按分取整往多收的方向）。有腿缺报价为 None。"""
    lim = entry_limit(legs_of(p.stream_sym, p.E, p.short, p.long), bid, ask, work_k(frac))
    if lim is None:
        return None
    return min(lim, credit_floor(p))


def credit_floor(p: Plan) -> float:
    """改价的权利金底线（净价，收为负）：CREDIT_FLOOR × 下单时对手价，按分取整往多收的方向。"""
    return math.floor(round(CREDIT_FLOOR * p.net * 100, 6)) / 100


def work_quote(p: Plan, bid, ask, frac: float) -> dict | None:
    """手动挂单看的一行（live.quote）：此刻的对手价、中间价净价，挂单期进度对应的 k 与理想限价（= work_limit，收为负）。"""
    legs = legs_of(p.stream_sym, p.E, p.short, p.long)
    lim = work_limit(p, bid, ask, frac)
    if lim is None:
        return None
    nat = float(executable_net(legs, bid, ask))
    mid = sum(x.ratio * (float(b) + float(a)) / 2 for x, b, a in zip(legs, bid, ask))
    return {"nat": nat, "mid": mid, "k": work_k(frac), "limit": lim}


def entry_time(s: Stream) -> time:
    return ENTRY[s.sym]


def tier_of(variant: str = DEFAULT_VARIANT) -> Tier:
    return VARIANTS[variant]
