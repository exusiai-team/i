"""G11：A / B 的门槛与平仓组合（组合层，$25k 整数张，slip 0.5；IS 选，REP 样本外）。

门槛：ts = VIX/VIX3M < 1 才开，分别用在"只有 IWM 周五"、"所有周五流"、"所有流"。
SPY 多天流（spy_fri5 / spy_thu6 / spy_thu8）的平仓：现状止盈 30%；持有到期；止盈 50%；
"还剩 ≥ 3 个交易日时赚够 50% 才平，否则拿到期"（G03：剩很多天时赚到一半就该平，最后几天拿着）；止盈 30% + 2 倍权利金止损。
"""
from __future__ import annotations

from final import _sig
from g_lib import TIERS, fmt, report, tier


def ts_ok(t0, p):
    return _sig()[t0]["ts"] < 1.0


FRI = ("iwm_fri1", "spy_fri1_w", "spy_fri5")
ALL = ("iwm_fri1", "iwm_mon1", "iwm_mon2", "spy_fri1_w", "spy_fri5", "spy_thu6", "spy_thu8")
SPY_MULTI = ("spy_fri5", "spy_thu6", "spy_thu8")
EXITS = {
    "止盈30%（现状）": None,
    "持有到期": lambda s: False,
    "止盈50%": lambda s: s["gain"] >= 0.5,
    "剩≥3天且赚50%才平": lambda s: s["gain"] >= 0.5 and s["tl"] >= 3,
    "剩≥3天且赚30%才平": lambda s: s["gain"] >= 0.3 and s["tl"] >= 3,
    "止盈30%+2倍止损": lambda s: s["gain"] >= 0.3 or s["gain"] <= -2.0,
}

if __name__ == "__main__":
    for name in ("A", "B"):
        print(f"\n===== {name}")
        for glabel, gate in (("无门槛", ()), ("IWM周五 ts<1", ("iwm_fri1",)), ("所有周五流 ts<1", FRI), ("所有流 ts<1", ALL)):
            ent = {n: ts_ok for n in gate if n in TIERS[name]}
            for elabel, rule in EXITS.items():
                rules = None if rule is None else {n: rule for n in SPY_MULTI}
                eq, _ = tier(name, rules=rules, entry=ent)
                print(f"{glabel:14s} {elabel:14s} {fmt(report(eq))}", flush=True)
