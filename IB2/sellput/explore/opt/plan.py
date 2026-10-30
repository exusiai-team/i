"""每日下单计划（可反复执行），按 strategy.TIERS 输出今天要开的价差、止盈挂单、到期日要平的仓与停损要平的仓。

一天跑两次（默认档 strategy.DEFAULT_TIER，其余档见 strategy.py）：
  美东 13:30  mode="open"：开 IWM 流的新仓（strategy.ENTRY_TIME；盘中报价研究 intraday/s6_midday.py、s8_cands.py：13:30 开仓同 Δ 多收 5%–11% 权利金，
              每 1 美元风险多赚约 0.3%–0.5%，保留段成立）。开仓门槛（VIX ≤ 30、周五流 VIX / VIX3M < 1）用"此刻实时值或前一交易日收盘值
              任一通过"（与回测的 union 门槛同义：回测里是开仓日收盘或前一日收盘任一通过，13:30 时收盘未知，用实时值代替）。
  美东 15:50–15:55  mode="close"：到期日处理、收盘停损（带 stop 的流：开仓日之后、到期前，平仓成本 ≥ (1 + stop) × 权利金就平；
              带 vix_stop 的流（strategy.STOP_BY_TIER；2026-10-10 撤回后没有档在用）：开仓日之后、到期前，此刻 VIX > vix_stop 就平），
              以及 SPY 流的新仓（SPY 分钟报价 2020-01 起，13:30 开仓在选参段与向前滚动都输 15:50，intraday/s9_spy.py、S14）。

选腿与回测完全相同（delta 反解自真实盘口、长腿 = 短腿 − 宽度×F、限价 = 中间价 − 0.5×半价差）。
strategy.INDEX_VEHICLE 的流（spy_fri2）先试 SPXW（Section 1256、现金结算，intraday/e20_index.py），张数 < INDEX_MIN_QTY 退回 SPY；
需要在 chains 里多传 "SPXW" 的链，不传就照旧开 SPY。
没成交时最多改价到 floor_credit_per_share（strategy.CHASE_SLIP：iwm_mon1 / iwm_mon2 不追价，其余让到 mid − 1.0×半价差），再不成交当天不开。
交易日历：用 SPY 挂牌的每日到期日当“未来交易日”（SPY 每个交易日都有到期）。
到期日（IBKR 规则，strategy.EXPIRY_BAND）：15:50–15:55 再跑一次。长腿 < 现价 < 短腿 × (1 + 0.25%) 的价差只买回短腿，
长腿任其作废；两腿都价外任其作废；两腿都价内（现价 ≤ 长腿）任其行权对冲，IBKR 行权 / 被行权不收佣金，不用平。

演练：python plan.py --tier VS15 --equity 25000 --replay 2026-09-25   （用 ThetaData EOD 缓存当天收盘盘口，mode="all" 两步一起；
      不带在场仓位，额度与尾部预算按空仓算，会比实盘宽。逐日连着回放、带持仓的核对见 intraday/e13_replay.py）
实盘：把券商实时盘口整理成 {sym: DataFrame(expiration, right[C/P], strike, bid, ask)} 传给 plan()，
      连同当时的 VIX 与 VIX3M、前一交易日收盘的 VIX 与 VIX3M（门槛要用）。多天流另查 strategy.fomc_days()（持有期内有 FOMC 决议日不开）。
      持仓要带 "opened"（开仓日），收盘停损只在开仓日之后才查。
单测：python -m unittest -v test_plan.py（opt 目录，离线，手搭小链核对按档出场、VIX 停损、改价底线、指数期权替代）。
"""
from __future__ import annotations

import argparse
import math
from datetime import date

import numpy as np
import polars as pl

from chain import enrich
from strategy import (CHASE_SLIP, CHASE_SLIP_DEFAULT, DEFAULT_TIER, ENTRY_TIME, EXPIRY_BAND, INDEX_MIN_QTY, INDEX_UNDERLYING,
                      INDEX_VEHICLE, MAX_UTIL, STREAMS, TAIL_CAP, TIERS, TS_MAX, VIX_MAX, cap_mult, fomc_days, fomc_ok, normal_gap,
                      rv20, stream_of, tail_scen, ts_ok, vol_mult)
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


def _legs(q, today: date, E: date, s):
    """某只标的的链上按 s 选腿、算限价与每张最大亏损：(sh, lg, mid, limit, ml)；选不出时返回原因。"""
    q = enrich(q.with_columns(pl.lit(today).alias("date")))
    if not (q["expiration"] == E).any():
        return f"没有 {E} 到期"
    legs = _pick(q, E, s.delta, s.width)
    if legs is None:
        return "选不出腿"
    sh, lg = legs
    mid = sh["mid"] - lg["mid"]
    limit = mid - SLIP * ((sh["ask"] - sh["bid"]) + (lg["ask"] - lg["bid"])) / 2
    if limit <= 0:
        return "限价收不到正权利金"
    return sh, lg, mid, limit, (sh["strike"] - lg["strike"] - limit) * 100


def _spot(q, today: date) -> float:
    return float(enrich(q.with_columns(pl.lit(today).alias("date")))["F"].drop_nulls().median())


def _gate(s, vix, vix3m) -> bool:
    return vix is not None and vix == vix and vix <= VIX_MAX and ts_ok(s, vix, vix3m)


def _close_debit(q: pl.DataFrame, E: date, short: float, long: float) -> float | None:
    """按回测同一记账（mid + SLIP × 半价差）买回整个价差的每股成本；缺报价时 None。"""
    puts = q.filter((pl.col("expiration") == E) & (pl.col("right") == "P"))
    a = puts.filter(pl.col("strike") == short)
    b = puts.filter(pl.col("strike") == long)
    if a.is_empty() or b.is_empty():
        return None
    sa, sb = a.row(0, named=True), b.row(0, named=True)
    if not (sa["ask"] > 0 and sb["ask"] > 0):
        return None
    mid = (sa["bid"] + sa["ask"]) / 2 - (sb["bid"] + sb["ask"]) / 2
    return mid + SLIP * ((sa["ask"] - sa["bid"]) + (sb["ask"] - sb["bid"])) / 2


def plan(tier: str, today: date, chains: dict, vix: float, equity: float, open_positions: list[dict] | None = None,
         vix3m: float | None = None, spots: dict | None = None, vix_prev: float | None = None, vix3m_prev: float | None = None,
         mode: str = "all", rv20: float | None = None) -> dict:
    """open_positions: [{"stream", "sym", "expiration", "short", "long", "qty", "credit", "max_loss", "opened"}]（credit/max_loss 为每张美元）。
    vix / vix3m：此刻的 VIX / VIX3M；vix_prev / vix3m_prev：前一交易日收盘值。某条流此刻或前一日收盘任一通过门槛（VIX ≤ 30，
    周五流另要 VIX / VIX3M < TS_MAX，缺 VIX3M 按不通过）就开。
    spots：{"IWM": 价, "SPY": 价}，尾部预算的情景基准（实盘传实时标的价；回测用收盘价）；缺省用期权链隐含远期中位数。
    mode："open"（13:30：开 ENTRY_TIME 为 13:30 的流 + 止盈挂单）、"close"（15:50–15:55：到期日处理 + 收盘停损 + 开 ENTRY_TIME
    为 15:50 的流）、"all"（演练，两步一起）。
    rv20：前一交易日收盘为止 IWM 与 SPY 20 日已实现波动的平均（strategy.rv20），只有 V 系（strategy.VOL_SIZE）要，
    当天新单的单笔比例乘 strategy.vol_mult；VSC15 / VC2（strategy.CAP_VOL）的尾部上限另乘 strategy.cap_mult。"""
    assert mode in ("open", "close", "all"), mode
    open_positions = open_positions or []
    out = {"open": [], "skip": [], "take_profit": [], "stop_close": [], "close_before_expiry": [], "settle_at_expiry": []}
    for p in open_positions:                         # 止盈挂单（GTC）、收盘停损与到期日处理
        s = stream_of(tier, p["stream"])
        if s.tp is not None and mode != "close":
            out["take_profit"].append({**p, "limit_debit_per_share": round(p["credit"] / 100 * (1 - s.tp), 2)})
        if mode == "open":
            continue
        if s.stop is not None and p["expiration"] > today:
            if "opened" not in p:
                out["skip"].append(f"{p['stream']} {p['expiration']}: 持仓缺 opened（开仓日），查不了收盘停损")
            elif p["opened"] < today and (q := chains.get(p["sym"])) is not None:
                debit = _close_debit(q, p["expiration"], p["short"], p["long"])
                limit = (1 + s.stop) * p["credit"] / 100
                if debit is None:
                    out["skip"].append(f"{p['stream']} {p['expiration']}: 缺报价，查不了收盘停损")
                elif debit >= limit:
                    out["stop_close"].append({**p, "close_debit_per_share": round(debit, 2), "stop_at": round(limit, 2),
                                              "reason": f"收盘停损：买回成本 ≥ (1 + {s.stop:g}) × 权利金，整组平掉"})
        if s.vix_stop is not None and p["expiration"] > today:
            if "opened" not in p:
                out["skip"].append(f"{p['stream']} {p['expiration']}: 持仓缺 opened（开仓日），查不了 VIX 停损")
            elif p["opened"] < today and vix == vix and vix > s.vix_stop:
                out["stop_close"].append({**p, "vix": vix, "stop_at": s.vix_stop,
                                          "reason": f"VIX 灾难停损：此刻 VIX {vix:.1f} > {s.vix_stop:g}，整组平掉"})
        if p["expiration"] == today and p["sym"] in INDEX_UNDERLYING:
            out["settle_at_expiry"].append({**p, "reason": "指数期权现金结算、欧式：按收盘结算价自动了结，不用处理"})
        elif p["expiration"] == today:
            q = chains.get(p["sym"])
            spot = float(enrich(q.with_columns(pl.lit(today).alias("date")))["F"].drop_nulls().median()) if q is not None else float("nan")
            if spot <= p["long"]:
                out["settle_at_expiry"].append({**p, "spot": spot, "reason": "两腿都价内：长腿自动行权、短腿被行权，股票对冲，IBKR 不收佣金，不用平"})
            elif not spot >= p["short"] * (1 + EXPIRY_BAND):
                out["close_before_expiry"].append({**p, "spot": spot, "action": "buy_short",
                                                   "reason": f"现价夹在两行权价之间或离短腿 <{EXPIRY_BAND:.2%}：收盘前只买回短腿，长腿任其作废"})
    when = {"open": ("13:30",), "close": ("15:50",), "all": ("13:30", "15:50")}[mode]
    todays = [n for n in TIERS[tier] if STREAMS[n].weekday == today.weekday() and ENTRY_TIME[STREAMS[n].sym] in when]
    if not todays:
        return out
    if not any(_gate(STREAMS[n], vix, vix3m) or _gate(STREAMS[n], vix_prev, vix3m_prev) for n in todays):
        out["skip"].append(f"VIX 此刻 {vix:.1f}、前一日收盘 {vix_prev if vix_prev is not None else '缺'}：今天的流门槛都不过，不开新仓")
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
            spots[sym] = _spot(q, today)
        shock = shocked(spots, tail_scen(tier))
        for ix, etf in INDEX_UNDERLYING.items():     # 指数按对应 ETF 同幅度冲击：情景价 = ETF 情景价 × (指数现价 / ETF 现价)
            if (qi := chains.get(ix)) is not None:
                r = _spot(qi, today) / spots[etf]
                for x in shock:
                    x[ix] = x[etf] * r
            elif any(p["sym"] == ix for p in live):
                raise ValueError(f"{tier} 的尾部预算需要 {ix} 期权链估现价（有 {ix} 持仓）")
        if (cm := cap_mult(tier, rv20)) is not None:
            caps = tuple(c * m for c, m in zip(caps, cm))
        book = [sum(p["qty"] * unit_payoff([(p["short"], -1), (p["long"], 1)], x[p["sym"]]) for p in live) for x in shock]
    mult = vol_mult(tier, rv20)
    # 按开仓时刻先后抢额度（IWM 13:30 在前、SPY 15:50 在后，同时刻按 TIERS 顺序）：与实盘两次运行、回测 L 口径一致；
    # 只影响 mode="all"（演练把两步合在一起），"open" / "close" 每次只有一个时刻的流。
    for name, rf in sorted(TIERS[tier].items(), key=lambda kv: ENTRY_TIME[STREAMS[kv[0]].sym]):
        rf *= mult
        s = stream_of(tier, name)
        if name not in todays:
            continue
        if not (_gate(s, vix, vix3m) or _gate(s, vix_prev, vix3m_prev)):
            ts = f"{vix / vix3m:.3f}" if vix3m else "缺 VIX3M"
            tp_ = f"{vix_prev / vix3m_prev:.3f}" if vix_prev and vix3m_prev else "缺"
            out["skip"].append(f"{name}: 此刻 VIX {vix:.1f}、VIX/VIX3M {ts}，前一日收盘 VIX {vix_prev}、{tp_}：门槛都不过"
                               f"（VIX ≤ {VIX_MAX}{'，周五流 VIX/VIX3M < ' + str(TS_MAX) if s.ts_gate else ''}）")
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
        # 先试 Section 1256 指数期权（strategy.INDEX_VEHICLE）；选不出腿、或额度与尾部预算之后张数 < INDEX_MIN_QTY，就退回原 ETF
        order = None
        for sym in [v for v in (INDEX_VEHICLE.get(name),) if v in chains] + [s.sym]:
            q = chains.get(sym)
            r = f"没有 {sym} 期权链" if q is None else _legs(q, today, E, s)
            if isinstance(r, str):
                out["skip"].append(f"{name}: {sym} {r}")
                continue
            sh, lg, mid, limit, ml = r
            qty = math.floor(min(rf * equity, room) / ml)
            pay, note = None, None
            if qty >= 1 and shock is not None:
                pay = [unit_payoff([(sh["strike"], -1), (lg["strike"], 1)], x[sym]) for x in shock]
                capped = int(cap_units(qty, pay, book, caps, equity))
                note = f"{name}: 尾部预算把 {qty} 张削到 {capped} 张" if capped < qty else None
                qty = capped
            if sym != s.sym and qty < INDEX_MIN_QTY:
                out["skip"].append(f"{name}: {sym} 只开得出 {qty} 张（< {INDEX_MIN_QTY}），改开 {s.sym}")
                continue
            order = (sym, sh, lg, mid, limit, ml, qty, pay, note)
            break
        if order is None:
            continue
        sym, sh, lg, mid, limit, ml, qty, pay, note = order
        if note:
            out["skip"].append(note)
        if qty < 1:
            if pay is None:
                out["skip"].append(f"{name}: 每张最大亏损 ${ml:,.0f} > 可用额度 ${min(rf * equity, room):,.0f}")
            continue
        if pay is not None:
            book = [b + qty * p for b, p in zip(book, pay)]
        room -= qty * ml
        out["open"].append({"stream": name, "sym": sym, "action": "SELL put spread (limit)", "expiration": E,
                            "short": sh["strike"], "long": lg["strike"], "short_delta": round(float(sh["delta"]), 3), "qty": qty,
                            "limit_credit_per_share": round(limit, 2), "mid": round(mid, 2), "max_loss_total": round(qty * ml),
                            "floor_credit_per_share": round(mid - CHASE_SLIP.get(name, CHASE_SLIP_DEFAULT)
                                                            * ((sh["ask"] - sh["bid"]) + (lg["ask"] - lg["bid"])) / 2, 2),
                            "take_profit_debit_per_share": None if s.tp is None else round(limit * (1 - s.tp), 2),
                            "exit": (("持有到期（现金结算，到期不用处理）" if sym in INDEX_UNDERLYING else
                                      f"持有到期（到期日现价在两行权价之间或离短腿 <{EXPIRY_BAND:.2%} 则收盘前买回短腿）") if s.tp is None
                                     else f"止盈 {s.tp:.0%}，否则持有到期")
                                    + ("" if s.stop is None or s.h < 2 else f"；开仓日之后的 15:50 买回成本 ≥ {1 + s.stop:g} × 权利金就平")
                                    + ("" if s.vix_stop is None else f"；开仓日之后、到期前的 15:50–15:55 VIX > {s.vix_stop:g} 就平")})
    return out


def replay(tier: str, day: date, equity: float) -> dict:
    from data import load, yf_daily
    syms = {STREAMS[n].sym for n in TIERS[tier]} | {"SPY"}
    chains = {s: load(s, 50, start=day, end=day).drop("date") for s in syms}
    for ix in {INDEX_VEHICLE[n] for n in TIERS[tier] if n in INDEX_VEHICLE}:     # SPXW 的 EOD 缓存是 dte60
        chains[ix] = load(ix, 60, start=day, end=day).drop("date")

    def last(t, before: bool):
        d = yf_daily(t).sort("date")
        c = (d.filter(pl.col("date") < day).tail(1) if before else d.filter(pl.col("date") == day))["close"]
        return float(c[0]) if len(c) and c[0] is not None else None
    vix, v3, pv, pv3 = last("^VIX", False), last("^VIX3M", False), last("^VIX", True), last("^VIX3M", True)
    spots = {s: float(c[0]) for s in ("IWM", "SPY") if len(c := yf_daily(s).filter(pl.col("date") == day)["close"])}
    rv = rv20({s: yf_daily(s).sort("date").filter(pl.col("date") < day)["close"].to_list() for s in ("IWM", "SPY")})
    return plan(tier, day, chains, vix if vix is not None else float("nan"), equity, vix3m=v3, spots=spots, vix_prev=pv, vix3m_prev=pv3,
                rv20=rv)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", default=DEFAULT_TIER, choices=list(TIERS))
    ap.add_argument("--equity", type=float, default=25_000)
    ap.add_argument("--replay", type=date.fromisoformat, required=True)
    a = ap.parse_args()
    r = replay(a.tier, a.replay, a.equity)
    for k, v in r.items():
        for x in v:
            print(k, x)
