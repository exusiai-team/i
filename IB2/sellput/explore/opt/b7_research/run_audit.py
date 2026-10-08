"""2026-09-29 重审入口：会计纠错（--stage accounting）与同风险前沿（--stage frontier）。

PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -B IB2/sellput/explore/opt/b7_research/run_audit.py --stage accounting
输出只写 out/reaudit_20260929/；旧 out/*.csv/json 不覆盖。"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics as st
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path[:0] = [str(OPT / "b2_gate_research"), str(OPT), str(HERE)]
import gate_lib as gl  # noqa: E402
import accounting as ac  # noqa: E402
import baseline as B  # noqa: E402
import protection as pr  # noqa: E402

OUT = HERE / "out" / "reaudit_20260929"
BUDGETS = (0.0025, 0.005, 0.01, 0.02)
README = ("readme", 0.5, 25000)


class Ctx:
    """离线环境、两套日历、按 (tier, basis, slip) 缓存的交易、IWM 盘口（每个 slip 一本）与保护腿。"""

    def __init__(self, need_prot=True):
        self.off = off = gl.Offline()
        import strategy as S
        self.S = S
        self.old_cal = off.calendar()
        self.cal = ac.stock_calendar(off)
        self.sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
        self.spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
        self._trades = {}
        self.prot = {}
        if need_prot:
            import selection as sel
            for slip in gl.SLIPS:
                b = sel.load_iwm_book(off, slip)
                for n, (w, o) in pr.VARIANTS.items():
                    self.prot[(n, slip)] = pr.gen(b, w, o)
                del b

    def trades(self, tier, basis, slip):
        k = (tier, basis, slip)
        if k not in self._trades:
            self._trades[k] = B.replay(self.off, tier, basis, slip, None, None, None)
        return self._trades[k]

    def conditions(self):
        for tier in B.TIERS:
            for basis in B.BASES:
                for slip in gl.SLIPS:
                    for cap in gl.CAPITALS:
                        yield tier, basis, slip, cap

    def run(self, tier, basis, slip, cap, cal=None, **kw):
        S = self.S
        kw.setdefault("risk_frac", gl.RISK_FRAC)
        caps = S.TAIL_CAP[tier]
        cs = kw.pop("cap_scale", 1.0)
        if cs != 1.0:                       # 只收紧尾部上限（cs ≤ 1），不放宽
            assert cs <= 1.0
            caps = {wd: tuple(c * cs for c in v) for wd, v in caps.items()}
        return ac.simulate(self.trades(tier, basis, slip), cal or self.cal, kw.pop("risk_frac"), cap, self.spot, self.sym,
                           S.tail_scen(tier), caps, **kw)

    def metrics(self, eq, cap):
        scaled = eq.with_columns(pl.col("equity") / cap)
        r = self.off.report(scaled)
        return {"cagr": float(r["cagr"]), "dd": float(r["dd"]), "sharpe": float(self.off.sharpe_full(scaled)),
                "worst_m": float(r["worst_m"]), "REP": float(r["REP"]), "REP_dd": float(r["REP_dd"])}


def verdict(rows, base):
    """原两条晋级通道（evaluate.compare 同口径），两档分别判定。"""
    out = {}
    for tier in B.TIERS:
        pairs = [(r, base[(r["tier"], r["basis"], r["slip"], r["capital"])]) for r in rows if r["tier"] == tier]
        if not pairs:
            continue
        cal = lambda x: x["cagr"] / -x["dd"]
        dc = [(a["cagr"] - b["cagr"]) * 100 for a, b in pairs]
        dd = [(-a["dd"] + b["dd"]) * 100 for a, b in pairs]
        dcal = [cal(a) / cal(b) - 1 for a, b in pairs]
        dual = sum(1 for c, d in zip(dc, dd) if c >= -1e-9 and d <= 1e-9)
        cok = sum(1 for x in dcal if x > 1e-9)
        out[tier] = {"n": len(pairs), "median_dcagr_pp": st.median(dc), "median_ddd_pp": st.median(dd),
                     "median_dcalmar": st.median(dcal), "dual_ok": dual, "calmar_improved": cok,
                     "dd_shallower": sum(1 for d in dd if d < -1e-9),
                     "dual_pass": dual >= 10 and (st.median(dc) >= 10 or -st.median(dd) >= 2),
                     "calmar_pass_pre_frontier": cok >= 10 and st.median(dcal) >= 0.15}
    return out


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- 阶段 1

def stage_accounting():
    cx = Ctx()
    off = cx.off
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {"calendar_old": [str(cx.old_cal[0]), str(cx.old_cal[-1]), len(cx.old_cal)],
               "calendar_full": [str(cx.cal[0]), str(cx.cal[-1]), len(cx.cal)]}

    # 1) 旧 688 日历基线对正式 CSV
    ref = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): r
           for r in csv.DictReader(B.REFERENCE.open(encoding="utf-8", newline=""))}
    max_err, base_old, base_new, frozen_units = 0.0, {}, {}, {}
    for c in cx.conditions():
        r = cx.run(*c, cal=cx.old_cal)
        m = cx.metrics(r["eq"], c[3])
        for k in ("cagr", "dd", "sharpe", "REP", "REP_dd", "worst_m"):
            e = abs(m[k] - float(ref[c][k]))
            max_err = max(max_err, e)
            assert math.isclose(m[k], float(ref[c][k]), abs_tol=1e-10, rel_tol=1e-10), (c, k)
        base_old[c] = {"tier": c[0], "basis": c[1], "slip": c[2], "capital": c[3], **m}
        n = cx.run(*c)
        ac.reconcile(n, c[3])
        base_new[c] = {"tier": c[0], "basis": c[1], "slip": c[2], "capital": c[3], **cx.metrics(n["eq"], c[3]),
                       "trades": len(n["done"])}
        assert len(n["done"]) == len(r["done"]) and n["cut"] == r["cut"], c
        frozen_units[c] = {id(tr): u for tr, u in n["done"]}
        base_new[c]["_eq"] = n["eq"]
    summary["baseline_old_vs_csv_max_abs_err"] = max_err
    summary["baseline_full_vs_old"] = {
        "max_abs_dcagr": max(abs(base_new[c]["cagr"] - base_old[c]["cagr"]) for c in base_old),
        "max_abs_ddd": max(abs(base_new[c]["dd"] - base_old[c]["dd"]) for c in base_old),
        "sharpe_readme": {t: [base_old[(t, *README)]["sharpe"], base_new[(t, *README)]["sharpe"]] for t in B.TIERS}}
    print("baseline: old-cal vs CSV max err", max_err, "| full-cal", summary["baseline_full_vs_old"])

    # 2) 旧口径（overlay on 688）复现 + 新口径 frozen / exec，384 × 2
    rows, ledgers = [], {}
    for name in pr.VARIANTS:
        for budget in BUDGETS:
            pr.BUDGET = budget
            for c in cx.conditions():
                tier, basis, slip, cap = c
                prot = cx.prot[(name, slip)]
                # 旧口径
                o = cx.run(*c, cal=cx.old_cal)
                dates = o["eq"]["date"].to_list()
                oeq, per = pr.overlay(dates, o["eq"]["equity"].to_numpy(), prot, cap)
                om = cx.metrics(pl.DataFrame({"date": dates, "equity": oeq, "util": o["eq"]["util"]}), cap)
                bp, bt_, _ = ac.peak_trough(dates, o["eq"]["equity"].to_numpy())
                old_win = sum(x[2] for x in per if bp <= x[0] <= bt_)
                row = {"variant": name, "budget": budget, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                       "old_cagr": om["cagr"], "old_dd": om["dd"], "old_prot_total": sum(x[2] for x in per),
                       "old_window_by_t0": old_win, "old_puts": len(per)}
                be = base_new[c]["_eq"]
                bpk, btr, bdd = ac.peak_trough(be["date"].to_list(), be["equity"].to_numpy())
                for mode in ("frozen", "exec"):
                    kw = {"frozen": frozen_units[c]} if mode == "frozen" else {}
                    r = cx.run(*c, prot=prot, budget=budget, **kw)
                    err = ac.reconcile(r, cap)
                    terr = ac.trade_ledger_check(r, cx.cal)
                    assert terr < 1e-6 * cap, terr
                    m = cx.metrics(r["eq"], cap)
                    L = r["ledger"]
                    w = ac.window(L, bpk, btr)
                    own = ac.peak_trough(L["date"].to_list(), L["equity"].to_numpy())
                    row.update({f"{mode}_{k}": v for k, v in m.items() if k in ("cagr", "dd", "sharpe", "REP", "REP_dd")})
                    row.update({f"{mode}_prot_total": float(L["prot_pnl"].sum()), f"{mode}_prot_buy": float(L["prot_buy"].sum()),
                                f"{mode}_prot_fee": float(L["prot_fee"].sum()), f"{mode}_prot_slip": float(L["prot_slip"].sum()),
                                f"{mode}_puts": len(r["prot_done"]), f"{mode}_prot_cut": r["prot_cut"],
                                f"{mode}_short_trades": len(r["done"]), f"{mode}_short_cut": r["cut"],
                                f"{mode}_win_prot": w["prot_pnl"], f"{mode}_win_short": w["short_pnl"],
                                f"{mode}_own_peak": str(own[0]), f"{mode}_own_trough": str(own[1]),
                                f"{mode}_open_end": len(r["open_end"]), f"{mode}_recon_err": err})
                    if (tier, basis, slip, cap) == (tier, *README) and budget == 0.01:
                        ledgers[(name, tier, mode)] = L
                row.update({"base_peak": str(bpk), "base_trough": str(btr), "base_dd": bdd,
                            "base_cagr": base_new[c]["cagr"], "base_dd_m": base_new[c]["dd"]})
                rows.append(row)
            print(name, budget, "done")
    write_csv(OUT / "accounting_rows.csv", rows)
    for (name, tier, mode), L in ledgers.items():
        L.write_csv(OUT / f"ledger_{tier}_{name}_1pct_{mode}_readme.csv")
    base_old_d = {c: v for c, v in base_old.items()}
    base_new_d = {c: {k: v for k, v in x.items() if k != "_eq"} for c, x in base_new.items()}
    write_csv(OUT / "baseline_fullcal.csv", list(base_new_d.values()))

    # 3) 判定：旧口径对旧基线、新口径对新日历基线，同一晋级门槛
    ver = {}
    for name in pr.VARIANTS:
        for budget in BUDGETS:
            sel = [r for r in rows if r["variant"] == name and r["budget"] == budget]
            pick = lambda p: [{"tier": r["tier"], "basis": r["basis"], "slip": r["slip"], "capital": r["capital"],
                               "cagr": r[f"{p}_cagr"], "dd": r[f"{p}_dd"]} for r in sel]
            ver[f"{name}@{budget}"] = {"old": verdict(pick("old"), base_old_d), "frozen": verdict(pick("frozen"), base_new_d),
                                       "exec": verdict(pick("exec"), base_new_d)}
    summary["verdict"] = ver
    summary["readme_window"] = {f"{r['tier']}|{r['variant']}@{r['budget']}": {
        "base_window": [r["base_peak"], r["base_trough"], r["base_dd"]], "old_by_t0": r["old_window_by_t0"],
        "frozen_mtm": r["frozen_win_prot"], "exec_mtm": r["exec_win_prot"], "old_total": r["old_prot_total"],
        "frozen_total": r["frozen_prot_total"], "exec_total": r["exec_prot_total"],
        "old_puts": r["old_puts"], "frozen_puts": r["frozen_puts"], "exec_puts": r["exec_puts"],
        "frozen_dd": r["frozen_dd"], "exec_dd": r["exec_dd"], "exec_cagr": r["exec_cagr"], "base_cagr": r["base_cagr"]}
        for r in rows if (r["basis"], r["slip"], r["capital"]) == README}
    (OUT / "accounting_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for k, v in ver.items():
        print(k, {m: {t: (round(x["median_dcagr_pp"], 2), round(x["median_ddd_pp"], 2), round(x["median_dcalmar"], 4),
                          x["calmar_improved"], x["dd_shallower"], x["dual_ok"], x["dual_pass"] or x["calmar_pass_pre_frontier"])
                      for t, x in d.items()} for m, d in v.items()})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=("accounting", "frontier", "robust", "holdvalue", "j1screen", "j1run", "j1srun", "p5", "j3", "p5check", "p5s", "p5scheck"), required=True)
    a = ap.parse_args()
    {"accounting": stage_accounting, "frontier": lambda: __import__("frontier").main(),
     "robust": lambda: __import__("frontier").robustness(),
     "holdvalue": lambda: __import__("frontier").hold_value(),
     "j1screen": lambda: __import__("allocation").screen_main(),
     "j1run": lambda: __import__("allocation").run_main(),
     "j1srun": lambda: __import__("allocation").run_main(shallow_guard=True),
     "p5": lambda: __import__("extensions").p5_main(),
     "j3": lambda: __import__("extensions").j3_main(),
     "p5check": lambda: __import__("extensions").p5_check(),
     "p5s": lambda: __import__("extensions").p5_main(shallow=True),
     "p5scheck": lambda: __import__("extensions").p5_check(shallow=True)}[a.stage]()
