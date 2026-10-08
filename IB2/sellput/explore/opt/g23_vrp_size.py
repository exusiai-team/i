"""G23：按事前"贵不贵"给周一流定仓位（周五流对照）。特征 = cr_rv（权利金/宽度 ÷ IWM 20 日实现日波动）或 vrpwk
（短腿隐含方差 ÷ 过去 12 个同类区间实现方差），三分位切点只用 IS。每档一个倍数（≤ 1，不超过现行单笔比例，尾部不变差），
先看现行倍数 A × 1.10 下的效果，再在"IS 回撤不超过现行 A"的约束下重选整体倍数。$25k 与 $1M，slip 0.5，现行门槛与 FOMC 规则。"""
from __future__ import annotations

from datetime import date

import numpy as np

from g08_richness import ts_ok
from g22_vrp import IDX, interval_rv, rv
from g_lib import fmt, report, simulate, stream_trades
from strategy import STREAMS as S2, fomc_ok, _A0

CUT = date(2025, 9, 24)


def feat(t0, p, name, wd):
    i = IDX.get(t0)
    if i is None:
        return np.nan
    c0 = p["m"][0] + 0.5 * p["h"][0]
    W = (p["Ks"] - p["Kl"]) * 100
    if name == "cr_rv":
        return (-c0 / W) / rv(i, 20)
    T = (p["E"] - t0).days / 365
    return p["iv"][0] ** 2 * T / interval_rv(i, wd)


def tagged(sym, wd, H, dl, w, rule, ent, fname):
    from g_lib import panel
    ts = stream_trades(sym, wd, H, dl, w, rule, 0.5, ent)
    P = panel(sym)[(wd, H, dl, w)]
    for x in ts:
        x.info = {"f": feat(x.t0, P[x.t0], fname, wd)}
    return ts


def cuts(ts):
    """三分位切点只用 IS（≤ 2025-09-24）。"""
    v = np.array([x.info["f"] for x in ts if x.t0 <= CUT and np.isfinite(x.info["f"])])
    return np.quantile(v, [1 / 3, 2 / 3])


def book(fname, mult_mon, mult_fri, k):
    mon2_ok = lambda t0, p: fomc_ok(S2["iwm_mon2"], t0, p["E"])
    thu6_ok = lambda t0, p: fomc_ok(S2["spy_thu6"], t0, p["E"])
    fri = tagged("IWM", 4, 1, 0.20, 0.08, None, ts_ok, fname)
    mon = tagged("IWM", 0, 1, 0.20, 0.08, None, None, fname)
    for ts, mult in ((fri, mult_fri), (mon, mult_mon)):
        c = cuts(ts)
        for x in ts:
            f = x.info["f"]
            b = 1 if not np.isfinite(f) else (0 if f < c[0] else (1 if f < c[1] else 2))
            x.info["scale"] = mult[b]
    return {"iwm_fri1": (fri, _A0["iwm_fri1"] * k), "iwm_mon1": (mon, _A0["iwm_mon1"] * k),
            "iwm_mon2": (stream_trades("IWM", 0, 2, 0.20, 0.02, None, 0.5, mon2_ok), _A0["iwm_mon2"] * k),
            "spy_thu6": (stream_trades("SPY", 3, 6, 0.30, 0.02, lambda s: s["gain"] >= 0.3, 0.5, thu6_ok), _A0["spy_thu6"] * k)}


if __name__ == "__main__":
    ONE = (1.0, 1.0, 1.0)
    base25 = report(simulate(book("cr_rv", ONE, ONE, 1.10))[0])
    print(f"现行 A（×1.10）               $25k {fmt(base25)}")
    cap = base25["IS_dd"]
    for fname in ("cr_rv", "vrpwk"):
        for lab, mm, mf in (("周一 低档不开", (0.0, 1.0, 1.0), ONE), ("周一 低档半仓", (0.5, 1.0, 1.0), ONE),
                            ("周一 0.5/0.75/1", (0.5, 0.75, 1.0), ONE), ("周五 低档半仓（对照）", ONE, (0.5, 1.0, 1.0))):
            r = report(simulate(book(fname, mm, mf, 1.10))[0])
            # 在 IS 回撤不超过现行 A 的前提下，把整体倍数往上加（步长 0.05；超过 100% 额度时引擎自动截）
            best_k, best = 1.10, r
            for k in np.arange(1.15, 1.61, 0.05):
                rr = report(simulate(book(fname, mm, mf, k))[0])
                if rr["IS_dd"] >= cap - 1e-9 and rr["IS"] > best["IS"]:
                    best_k, best = k, rr
            r1m = report(simulate(book(fname, mm, mf, best_k), 1_000_000)[0])
            print(f"{fname} {lab:16s} ×1.10  {fmt(r)}")
            print(f"{fname} {lab:16s} ×{best_k:.2f}  {fmt(best)}   | $1M {r1m['cagr']:.1%} / {r1m['dd']:.1%} REP {r1m['REP']:.0%}", flush=True)
