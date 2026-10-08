"""每日下单计划（可反复执行）：美东 15:45–15:55 跑一次，按 strategy.TIERS 输出今天要开的价差、止盈挂单、到期日要平的仓。

选腿与回测完全相同（delta 反解自真实盘口、长腿 = 短腿 − 宽度×F、限价 = 中间价 − 0.5×半价差）。
交易日历：用 SPY 挂牌的每日到期日当“未来交易日”（SPY 每个交易日都有到期）。
到期日（IBKR 规则，strategy.EXPIRY_BAND）：15:50–15:55 再跑一次。长腿 < 现价 < 短腿 × (1 + 0.25%) 的价差只买回短腿，
长腿任其作废；两腿都价外任其作废；两腿都价内（现价 ≤ 长腿）任其行权对冲，IBKR 行权 / 被行权不收佣金，不用平。

演练：python plan.py --tier A --equity 25000 --replay 2026-09-25   （用 ThetaData EOD 缓存当天收盘盘口）
实盘：把券商实时盘口整理成 {sym: DataFrame(expiration, right[C/P], strike, bid, ask)} 传给 plan()，
      连同当时的 VIX 与 VIX3M（周五流的期限结构门槛要用）。多天流另查 strategy.fomc_days()（持有期内有 FOMC 决议日不开）。
"""
from __future__ import annotations

import argparse
import math
from datetime import date

import numpy as np
import polars as pl

from chain import enrich
from strategy import (EXPIRY_BAND, MAX_UTIL, STREAMS, TAIL_CAP, TIERS, TS_MAX, VIX_MAX, fomc_days, fomc_ok, normal_gap,
                      tail_scen, ts_ok)
from tail import cap_units, shocked, unit_payoff

SLIP = 0.5


def _pick(q: pl.DataFrame, E: date, delta: float, width: float):
    puts = q.filter((pl.col("expiration") == E) & (pl.col("right") == "P")).sort("strike")
    live = puts.filter((pl.col("bid") > 0) & pl.col("delta").is_not_nan())
    if live.is_empty():
        return None
    s = live.row(int(np.argmin(np.abs(live["delta"].to_numpy() + delta))), named=True)
    if abs(abs(s["delta"]) - delta) > 0.08:
        return None
    target = s["strike"] - width * s["F"]
    cand = puts.filter(pl.col("strike") <= target + 1e-9)
    if cand.is_empty():
        return None
    l = cand.row(int(np.argmin(np.abs(cand["strike"].to_numpy() - target))), named=True)
    return s, l


def plan(tier: str, today: date, chains: dict, vix: float, equity: float, open_positions: list[dict] | None = None,
         vix3m: float | None = None, spots: dict | None = None) -> dict:
    """open_positions: [{"stream", "sym", "expiration", "short", "long", "qty", "credit", "max_loss"}]（credit/max_loss 为每张美元）。
    vix3m：当时的 VIX3M；周五流在 VIX / VIX3M ≥ TS_MAX 或缺 VIX3M 时不开。
    spots：{"IWM": 价, "SPY": 价}，尾部预算的情景基准（实盘传实时标的价；回测用收盘价）；缺省用期权链隐含远期中位数。"""
    open_positions = open_positions or []
    out = {"open": [], "skip": [], "take_profit": [], "close_before_expiry": [], "settle_at_expiry": []}
    for p in open_positions:                         # 止盈挂单（GTC）与到期日处理
        s = STREAMS[p["stream"]]
        if s.tp is not None:
            out["take_profit"].append({**p, "limit_debit_per_share": round(p["credit"] / 100 * (1 - s.tp), 2)})
        if p["expiration"] == today:
            q = chains.get(p["sym"])
            spot = float(enrich(q.with_columns(pl.lit(today).alias("date")))["F"].drop_nulls().median()) if q is not None else float("nan")
            if spot <= p["long"]:
                out["settle_at_expiry"].append({**p, "spot": spot, "reason": "两腿都价内：长腿自动行权、短腿被行权，股票对冲，IBKR 不收佣金，不用平"})
            elif not spot >= p["short"] * (1 + EXPIRY_BAND):
                out["close_before_expiry"].append({**p, "spot": spot, "action": "buy_short",
                                                   "reason": f"现价夹在两行权价之间或离短腿 <{EXPIRY_BAND:.2%}：收盘前只买回短腿，长腿任其作废"})
    if not vix <= VIX_MAX:
        out["skip"].append(f"VIX {vix:.1f} > {VIX_MAX}：今天不开新仓")
        return out
    spy = chains.get("SPY")
    if spy is None:
        raise ValueError("需要 SPY 期权链做交易日历")
    trading_days = sorted(e for e in spy["expiration"].unique().to_list() if e > today)
    live = [p for p in open_positions if p["expiration"] > today]
    room = MAX_UTIL * equity - sum(p["max_loss"] * p["qty"] for p in live)
    caps, shock, book = TAIL_CAP.get(tier, {}).get(today.weekday()), None, None
    if caps is not None:                              # 持仓尾部预算（tail.py，只在设了上限的开仓星期几）：旧仓 + 今天新单在情景下的到期内在价值 ≥ −上限 × 权益
        spots = dict(spots or {})
        for sym in ("IWM", "SPY"):
            if sym in spots:
                continue
            q = chains.get(sym)
            if q is None:
                raise ValueError(f"{tier} 的尾部预算需要 {sym} 期权链估现价")
            spots[sym] = float(enrich(q.with_columns(pl.lit(today).alias("date")))["F"].drop_nulls().median())
        shock = shocked(spots, tail_scen(tier))
        book = [sum(p["qty"] * unit_payoff([(p["short"], -1), (p["long"], 1)], x[p["sym"]]) for p in live) for x in shock]
    for name, rf in TIERS[tier].items():
        s = STREAMS[name]
        if today.weekday() != s.weekday:
            continue
        if not ts_ok(s, vix, vix3m):
            ts = f"{vix / vix3m:.3f}" if vix3m else "缺 VIX3M"
            out["skip"].append(f"{name}: VIX/VIX3M = {ts} ≥ {TS_MAX}（期限结构倒挂），周五流不开")
            continue
        if len(trading_days) < s.h:
            out["skip"].append(f"{name}: 交易日历不足")
            continue
        E = trading_days[s.h - 1]
        if (E - today).days > normal_gap(s.weekday, s.h):
            out["skip"].append(f"{name}: 到期 {E} 中间夹休市（长间隔不做）")
            continue
        if s.fomc_gate and E > max(fomc_days()):
            out["skip"].append(f"{name}: FOMC 日历只到 {max(fomc_days())}，先在 strategy.FOMC_FUTURE 补上之后的决议日")
            continue
        if not fomc_ok(s, today, E):
            out["skip"].append(f"{name}: 持有期 {today}→{E} 内有 FOMC 决议日，多天流不开")
            continue
        q = chains.get(s.sym)
        if q is None:
            out["skip"].append(f"{name}: 没有 {s.sym} 期权链")
            continue
        q = enrich(q.with_columns(pl.lit(today).alias("date")))
        if not (q["expiration"] == E).any():
            out["skip"].append(f"{name}: {s.sym} 没有 {E} 到期")
            continue
        legs = _pick(q, E, s.delta, s.width)
        if legs is None:
            out["skip"].append(f"{name}: 选不出腿")
            continue
        sh, lg = legs
        mid = sh["mid"] - lg["mid"]
        limit = mid - SLIP * ((sh["ask"] - sh["bid"]) + (lg["ask"] - lg["bid"])) / 2
        if limit <= 0:
            out["skip"].append(f"{name}: 限价收不到正权利金")
            continue
        ml = (sh["strike"] - lg["strike"] - limit) * 100
        qty = math.floor(min(rf * equity, room) / ml)
        if qty < 1:
            out["skip"].append(f"{name}: 每张最大亏损 ${ml:,.0f} > 可用额度 ${min(rf * equity, room):,.0f}")
            continue
        if shock is not None:
            pay = [unit_payoff([(sh["strike"], -1), (lg["strike"], 1)], x[s.sym]) for x in shock]
            capped = int(cap_units(qty, pay, book, caps, equity))
            if capped < qty:
                out["skip"].append(f"{name}: 尾部预算把 {qty} 张削到 {capped} 张")
            qty = capped
            if qty < 1:
                continue
            book = [b + qty * p for b, p in zip(book, pay)]
        room -= qty * ml
        out["open"].append({"stream": name, "sym": s.sym, "action": "SELL put spread (limit)", "expiration": E,
                            "short": sh["strike"], "long": lg["strike"], "short_delta": round(float(sh["delta"]), 3), "qty": qty,
                            "limit_credit_per_share": round(limit, 2), "mid": round(mid, 2), "max_loss_total": round(qty * ml),
                            "take_profit_debit_per_share": None if s.tp is None else round(limit * (1 - s.tp), 2),
                            "exit": f"持有到期（到期日现价在两行权价之间或离短腿 <{EXPIRY_BAND:.2%} 则收盘前买回短腿）" if s.tp is None else f"止盈 {s.tp:.0%}，否则持有到期"})
    return out


def replay(tier: str, day: date, equity: float) -> dict:
    from data import load, yf_daily
    syms = {STREAMS[n].sym for n in TIERS[tier]} | {"SPY"}
    chains = {s: load(s, 50, start=day, end=day).drop("date") for s in syms}
    vix = yf_daily("^VIX").filter(pl.col("date") == day)["close"]
    v3 = yf_daily("^VIX3M").filter(pl.col("date") == day)["close"]
    spots = {s: float(c[0]) for s in ("IWM", "SPY") if len(c := yf_daily(s).filter(pl.col("date") == day)["close"])}
    return plan(tier, day, chains, float(vix[0]) if len(vix) else float("nan"), equity,
                vix3m=float(v3[0]) if len(v3) else None, spots=spots)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", default="A", choices=list(TIERS))
    ap.add_argument("--equity", type=float, default=25_000)
    ap.add_argument("--replay", type=date.fromisoformat, required=True)
    a = ap.parse_args()
    r = replay(a.tier, a.replay, a.equity)
    for k, v in r.items():
        for x in v:
            print(k, x)
