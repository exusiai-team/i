"""F09：以 sellput/README.md 的计划 C（IWM 周末 + 周一→周二，单笔 70%）为底，贪心叠加其它收益流。

接受条件（防过拟合）：加入后 P0 / DEV / REP 三段 CAGR 都不降，且全段最大回撤不超过 13.5%。
所有流：VIX ≤ 30 才开（README 计划 C 的尾部规则：IWM 2000 年以来 ≥5% 的跳空全部发生在 VIX > 30）。
在场最大亏损合计 ≤ 100% 权益（Reg-T 现金覆盖口径）。
"""
from __future__ import annotations

from datetime import date

import polars as pl

from bt import stats
from final import run, summary

SEG = [("P0", None, date(2023, 12, 31)), ("DEV", date(2024, 1, 1), date(2025, 9, 24)), ("REP", date(2025, 9, 25), None)]


def S(sym, wd, h, delta, width, exit_, vix30=True):
    """h 个交易日后到期；日历跨度不超过“正常”跨度（排除中间夹节假日的长周末 / 长间隔）。"""
    rule = {"hold": {}, "tp50": {"tp": 0.5}, "tp30": {"tp": 0.3}}[exit_]
    normal = h + 2 * ((wd + h) // 5)          # 跨过几个周末就加几个 2 天
    cfg = {"sym": sym, "max_dte": 60 if sym == "SPXW" else 50, "spec": {"h": h, "max_gap": normal, "put": (delta, width)}, "rule": rule}
    return {"cfg": cfg, "entry": f"wd{wd}" + ("_vix30" if vix30 else ""), "scale": 1.0}


BASE = {"iwm_fri1": (S("IWM", 4, 1, 0.20, 0.08, "hold"), 0.7), "iwm_mon1": (S("IWM", 0, 1, 0.20, 0.08, "hold"), 0.7)}
CAND = {
    "spx_fri1_w": S("SPXW", 4, 1, 0.40, 0.08, "hold"),
    "spx_fri1_n": S("SPXW", 4, 1, 0.40, 0.02, "hold"),
    "spx_wed4": S("SPXW", 2, 4, 0.40, 0.02, "tp50"),
    "spx_wed4_w": S("SPXW", 2, 4, 0.30, 0.04, "tp50"),
    "iwm_thu4": S("IWM", 3, 4, 0.40, 0.02, "hold"),
    "iwm_thu4_w": S("IWM", 3, 4, 0.30, 0.04, "hold"),
    "spx_thu8": S("SPXW", 3, 8, 0.30, 0.02, "tp30"),
    "spx_thu8_w": S("SPXW", 3, 8, 0.30, 0.04, "tp30"),
    "iwm_mon2": S("IWM", 0, 2, 0.20, 0.02, "hold"),
    "iwm_tue5": S("IWM", 1, 5, 0.30, 0.04, "tp30"),
    "spx_fri5": S("SPXW", 4, 5, 0.40, 0.02, "tp30"),
    "spx_fri8": S("SPXW", 4, 8, 0.40, 0.02, "tp30"),
    "spx_core30": {"cfg": {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}},
                   "entry": "down_ma200"},
    "tlt_call21": {"cfg": {"sym": "TLT", "max_dte": 50, "spec": {"dte": 21, "lo": 18, "hi": 24, "call": (0.15, 0.08)}, "rule": {}}, "entry": "all"},
}
RF = (0.1, 0.2, 0.35)


def evaluate(streams: dict) -> dict:
    """streams[name] = (spec, rf)。每条流用自己的单笔风险：w = rf_i / RF0，risk_frac = RF0。"""
    rf0 = 0.1
    st = {n: {**spec, "w": rf / rf0} for n, (spec, rf) in streams.items()}
    eq, done = run(st, rf0, max_util=1.0, interest=True)
    s = summary(eq)
    seg = {n: stats(eq, a, z).get("cagr", float("nan")) for n, a, z in SEG}
    return {"cagr": s["all_cagr"], "dd": s["all_maxdd"], "sharpe": s["all_sharpe"], "worst_m": s["all_worst_m"], **seg, "n": len(done), "eq": eq}


def fmt(r):
    return f"CAGR {r['cagr']:.1%} DD {r['dd']:.1%} | P0 {r['P0']:.0%} DEV {r['DEV']:.0%} REP {r['REP']:.0%} | 最差月 {r['worst_m']:.1%} n={r['n']}"


def main():
    cur = dict(BASE)
    best = evaluate(cur)
    print("底：计划 C", fmt(best), flush=True)
    log = []
    while True:
        trial = []
        for name, spec in CAND.items():
            if name in cur:
                continue
            for rf in RF:
                r = evaluate({**cur, name: (spec, rf)})
                ok = r["dd"] >= -0.135 and all(r[k] >= best[k] - 1e-9 for k in ("P0", "DEV", "REP"))
                trial.append((ok, r["cagr"], name, rf, r))
                print(f"   +{name:12s} rf={rf:<5} {fmt(r)} {'✓' if ok else ''}", flush=True)
        good = [x for x in trial if x[0]]
        if not good:
            break
        _, _, name, rf, r = max(good, key=lambda x: x[1])
        cur[name] = (CAND[name], rf)
        best = r
        log.append((name, rf, fmt(r)))
        print(f"==> 加入 {name} rf={rf}: {fmt(r)}", flush=True)
    print("\n最终组合：", {k: v[1] for k, v in cur.items()})
    print(fmt(best))
    best["eq"].write_parquet("out/f09_eq.parquet")
    for x in log:
        print(x)


if __name__ == "__main__":
    main()
