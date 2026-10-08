"""可反复执行：每个交易日收盘前（美东 15:45–15:55）跑一次，按回测同一套规则给出今天的开仓单和止盈单。

输入：当天期权链快照（列：expiration, right[C/P], strike, bid, ask）、标的现价、昨收、账户权益、在场持仓。
  - 实盘：用券商实时盘口（IB 等）组装同样的表。
  - 演练/复盘：`python live.py --replay 2026-09-25` 用 ThetaData EOD 缓存当天收盘盘口重放。
规则（与回测一致，见 CORE）：
  1. 只在当天下跌（收盘 < 昨收）时开新仓。
  2. 到期 27–33 天、最接近 30 天的到期日；卖 |delta| 最接近 0.10 的 put，买低 8%×F 的 put（取不高于目标的最近行权价）。
  3. 张数 = floor(risk_frac × 权益 / 每组最大亏损)；所有在场最大亏损之和 ≤ max_util × 权益。
  4. 开仓后立刻挂 GTC 买回单：价格 = 开仓权利金 × (1 − tp)。没触发就持有到期（SPXW 现金结算）。
  5. 限价 = 组合中间价 − slip × 组合半价差（回测用 slip=0.5）。
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import polars as pl

from chain import enrich

CORE = {"sym": "SPXW", "dte": 30, "lo": 27, "hi": 33, "short_delta": 0.10, "width_pct": 0.08, "tp": 0.5,
        "entry": "down_day", "risk_frac": 0.03, "max_util": 0.6, "slip": 0.5, "mult": 100}


@dataclass
class Position:
    expiration: date
    k_short: float
    k_long: float
    qty: int
    credit: float          # 每股开仓权利金

    @property
    def max_loss(self) -> float:
        return (self.k_short - self.k_long - self.credit) * 100 * self.qty


def plan(chain: pl.DataFrame, today: date, close: float, prev_close: float, equity: float,
         positions: list[Position], rules: dict = CORE) -> dict:
    """返回 {"open": 开仓单或 None, "reason": 不开仓原因, "tp_orders": [...]}"""
    out = {"open": None, "reason": "", "tp_orders": []}
    for p in positions:
        out["tp_orders"].append({"action": "BUY_TO_CLOSE put spread", "expiration": p.expiration,
                                 "strikes": (p.k_short, p.k_long), "qty": p.qty, "limit": round(p.credit * (1 - rules["tp"]), 2),
                                 "tif": "GTC"})
    if rules["entry"] == "down_day" and not close < prev_close:
        out["reason"] = f"今天没跌（{close:.2f} ≥ 昨收 {prev_close:.2f}），不开新仓"
        return out
    q = enrich(chain.with_columns(pl.lit(today).alias("date")))
    exps = sorted(e for e in q["expiration"].unique().to_list() if rules["lo"] <= (e - today).days <= rules["hi"])
    if not exps:
        out["reason"] = "没有 27–33 天的到期日"
        return out
    E = min(exps, key=lambda e: (abs((e - today).days - rules["dte"]), e))
    puts = q.filter((pl.col("expiration") == E) & (pl.col("right") == "P")).sort("strike")
    live = puts.filter((pl.col("bid") > 0) & pl.col("delta").is_not_nan())
    if live.is_empty():
        out["reason"] = "该到期日没有有效 put 报价"
        return out
    s = live.row(int(np.argmin(np.abs(live["delta"].to_numpy() + rules["short_delta"]))), named=True)
    target = s["strike"] - rules["width_pct"] * s["F"]
    cand = puts.filter(pl.col("strike") <= target + 1e-9)
    if cand.is_empty():
        out["reason"] = "找不到保护腿行权价"
        return out
    l = cand.row(int(np.argmin(np.abs(cand["strike"].to_numpy() - target))), named=True)
    mid = s["mid"] - l["mid"]
    half = ((s["ask"] - s["bid"]) + (l["ask"] - l["bid"])) / 2
    limit = mid - rules["slip"] * half
    if limit <= 0:
        out["reason"] = "按限价收不到正权利金"
        return out
    per_spread = (s["strike"] - l["strike"] - limit) * rules["mult"]
    used = sum(p.max_loss for p in positions)
    qty = math.floor(min(rules["risk_frac"] * equity, rules["max_util"] * equity - used) / per_spread)
    if qty < 1:
        out["reason"] = (f"每组最大亏损 ${per_spread:,.0f} 超过本笔风险预算 ${rules['risk_frac'] * equity:,.0f}"
                         f"（或总占用已到上限）；小账户改用 SPY/XSP")
        return out
    out["open"] = {"action": "SELL_TO_OPEN put spread", "symbol": rules["sym"], "expiration": E, "dte": (E - today).days,
                   "short": s["strike"], "long": l["strike"], "short_delta": round(s["delta"], 3), "qty": qty,
                   "limit_credit": round(limit, 2), "mid_credit": round(mid, 2), "max_loss_total": round(per_spread * qty, 0),
                   "tp_limit": round(limit * (1 - rules["tp"]), 2)}
    return out


def replay(day: date, equity: float, rules: dict = CORE) -> dict:
    """用 ThetaData EOD 缓存重放某一天（盘口 = 当天收盘）。"""
    from books import settle_prices
    from data import load
    q = load(rules["sym"], 60, start=day, end=day)
    if q.is_empty():
        raise SystemExit(f"{day} 没有 {rules['sym']} 盘口缓存")
    px = settle_prices(rules["sym"])
    days = sorted(d for d in px if d <= day)
    return plan(q.drop("date"), day, px[days[-1]], px[days[-2]], equity, [], rules)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", type=date.fromisoformat, required=True)
    ap.add_argument("--equity", type=float, default=2_000_000)
    a = ap.parse_args()
    print(replay(a.replay, a.equity))
