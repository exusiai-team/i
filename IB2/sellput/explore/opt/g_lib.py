"""G 系列公共函数：从 g01 路径面板重放任意平仓规则 → bt.Trade → 与 f18_report 同口径的组合回测。

口径（与 f18_report / sellput README 相同）：$25k 起、整数张、不算利息、slip 0.5、在场最大亏损合计 ≤ 100% 权益、
开仓当天收盘 VIX ≤ 30（final.ENTRY 的 wd{k}_vix30）。段：P0 ≤ 2023-12-31 / DEV 2024-01-01 → 2025-09-24 / REP 2025-09-25 →。
选规则、选权重只看 P0 + DEV（IS）；REP 只做样本外报告。
"""
from __future__ import annotations

import pickle
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

from bt import Leg, Trade, portfolio, stats
from final import _sig

OUT = Path(__file__).resolve().parent / "out"
CUT = date(2025, 9, 24)
SEG = [("P0", None, date(2023, 12, 31)), ("DEV", date(2024, 1, 1), CUT), ("REP", date(2025, 9, 25), None)]
IS = ("IS", None, CUT)


@lru_cache(maxsize=None)
def panel(sym: str) -> dict:
    """(wd, H, delta, width) -> {t0: 路径 dict}"""
    rows = pickle.loads((OUT / f"g01_{sym}.pkl").read_bytes())
    out: dict = {}
    for p in rows:
        out.setdefault((p["wd"], p["H"], p["delta"], p["width"]), {})[p["t0"]] = p
    return out


def state(p: dict, k: int, slip: float) -> dict:
    """第 k 个收盘（k ≥ 1，到期日前）的状态，给平仓规则用。"""
    cost0 = p["m"][0] + slip * p["h"][0]
    credit = -cost0
    W = (p["Ks"] - p["Kl"]) * 100
    close = p["m"][k] - slip * p["h"][k]
    tl = int(p["tl"][k])
    iv, F = p["iv"][k], p["F"][k]
    sd = iv * np.sqrt(max(tl, 1) / 252) if np.isfinite(iv) and iv > 0 else np.nan
    return dict(k=k, H=p["H"], tl=tl, gain=(close - cost0) / credit, credit=credit, W=W,
                rem=-close, risk_left=W + close, dS=p["dS"][k], otm=np.log(F / p["Ks"]),
                z=np.log(F / p["Ks"]) / sd if sd == sd else np.nan, elapsed=k / p["H"])


def to_trade(p: dict, rule=None, slip: float = 0.5) -> Trade | None:
    """rule(state) -> bool：在第 k 个收盘平仓。None = 持有到期。与 bt.Book.realize 逐项一致。"""
    m, h, fee = p["m"], p["h"], p["fee"]
    cost0 = m[0] + slip * h[0]
    if cost0 >= 0:
        return None
    W = (p["Ks"] - p["Kl"]) * 100
    risk = W + cost0
    pnl = [m[0] - cost0 - fee]
    n = len(m)
    kind = None
    for k in range(1, n):
        if rule is not None and rule(state(p, k, slip)):
            pnl.append((m[k] - slip * h[k]) - fee - m[k - 1])
            dates, kind = p["dates"][:k + 1], "rule"
            break
        pnl.append(m[k] - m[k - 1])
    else:
        pnl.append(p["final"] - m[-1])
        dates, kind = list(p["dates"]) + [p["E"]], "expiry"
    legs = [Leg(p["E"], "P", p["Ks"], -1), Leg(p["E"], "P", p["Kl"], 1)]
    return Trade(p["t0"], legs, cost0, risk, dates, np.array(pnl), kind, {})


def vix_ok(t0: date, vmax: float = 30.0) -> bool:
    s = _sig().get(t0)
    return s is not None and (s["vix"] or 99) <= vmax


def stream_trades(sym, wd, H, delta, width, rule=None, slip=0.5, entry=None) -> list[Trade]:
    """entry(t0, path) -> bool：额外的开仓过滤（在 VIX ≤ 30 之外）。"""
    out = []
    for t0, p in sorted(panel(sym).get((wd, H, delta, width), {}).items()):
        if not vix_ok(t0) or (entry is not None and not entry(t0, p)):
            continue
        x = to_trade(p, rule, slip)
        if x is not None:
            out.append(x)
    return out


def simulate(streams: dict, notional: float | None = 25_000, max_util: float = 1.0):
    """streams[name] = (trades, 单笔风险比例)。按字典顺序抢额度（与 strategy.TIERS 相同）。
    某笔 x.info["scale"]（默认 1）再乘到这一笔的风险比例上，用来做"半仓"之类的逐笔调仓。"""
    trs = []
    for name, (ts, rf) in streams.items():
        for x in ts:
            sc = (x.info or {}).get("scale", 1.0)
            y = Trade(x.t0, x.legs, x.cost0, x.risk, x.dates, x.pnl, x.exit, {"w": rf * sc / 0.1, "stream": name})
            trs.append(y)
    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=max_util, cash_rate=None, integer_notional=notional)
    if notional:
        eq = eq.with_columns(pl.col("equity") / notional)
    return eq, done


def report(eq: pl.DataFrame) -> dict:
    s = stats(eq)
    r = {"cagr": s["cagr"], "dd": s["maxdd"], "sharpe": s["sharpe"], "worst_m": s["worst_m"]}
    for k, a, z in SEG + [IS]:
        x = stats(eq, a, z)
        r[k] = x.get("cagr", np.nan)
        r[k + "_dd"] = x.get("maxdd", np.nan)
        r[k + "_sh"] = x.get("sharpe", np.nan)
        r[k + "_wm"] = x.get("worst_m", np.nan)
    return r


def fmt(r: dict) -> str:
    return (f"{r['cagr']:7.1%} {r['dd']:7.1%} Sh {r['sharpe']:.2f} | IS {r['IS']:6.1%}/{r['IS_dd']:6.1%} "
            f"REP {r['REP']:6.1%}/{r['REP_dd']:6.1%} | P0 {r['P0']:4.0%} DEV {r['DEV']:4.0%} | 最差月 {r['worst_m']:.1%}")


# A/B 档的流：(sym, wd, H, delta, width, tp)
STREAMS = {
    "iwm_fri1": ("IWM", 4, 1, 0.20, 0.08, None), "iwm_mon1": ("IWM", 0, 1, 0.20, 0.08, None),
    "iwm_mon2": ("IWM", 0, 2, 0.20, 0.02, None), "spy_fri1_w": ("SPY", 4, 1, 0.40, 0.08, None),
    "spy_fri5": ("SPY", 4, 5, 0.40, 0.02, 0.3), "spy_thu6": ("SPY", 3, 6, 0.30, 0.02, 0.3),
    "spy_thu8": ("SPY", 3, 8, 0.30, 0.02, 0.3),
}
TIERS = {
    "A": {"iwm_fri1": 0.72, "iwm_mon1": 0.78, "iwm_mon2": 0.10, "spy_thu6": 0.02},
    "B": {"iwm_fri1": 0.80, "iwm_mon1": 0.74, "iwm_mon2": 0.16, "spy_fri1_w": 0.18, "spy_fri5": 0.15,
          "spy_thu6": 0.08, "spy_thu8": 0.02},
}


def tp_rule(x):
    return lambda s: s["gain"] >= x


def base_trades(name, rules: dict | None = None, slip=0.5, entry=None):
    sym, wd, H, dl, w, tp = STREAMS[name]
    rule = (rules or {}).get(name, tp_rule(tp) if tp is not None else None)
    ent = (entry or {}).get(name) if isinstance(entry, dict) else entry
    return stream_trades(sym, wd, H, dl, w, rule, slip, ent)


def tier(name: str, rules=None, slip=0.5, entry=None, weights=None, notional=25_000):
    w = weights or TIERS[name]
    return simulate({n: (base_trades(n, rules, slip, entry), rf) for n, rf in w.items()}, notional)
