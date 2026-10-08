"""E3 联合账户（计划 §7–§10）：冻结 B4/B4X × {模块一, 模块二, 两者等分} × alpha {10%, 20%}，每组 12 条件；
对照 = 同 alpha 留现金、B7 F2 前沿；另跑一个纯新模块 50/50 账户。C0 表一（无利息）为主，表二（双方计息）另列。

由 run_research.py --stage combined 调用；产物写 out/combined_*。
"""
from __future__ import annotations

import csv
import json
from datetime import date

import numpy as np
import polars as pl

import common as C
import ledger as L
import me_signals as SG
import run_research as R

SHALLOW = ((0.015, 0.01), (0.03, 0.02), (0.045, 0.03))
BOOT_SEED, NBOOT = 20260930, 2000


def historical_shocks(P, n=5):
    """冻结前（2023-06-01 之前、六个标的都有数据）等权平均最差的 n 个 1 日与 n 个 2 日联合跌幅，冲击 = −复权收益。"""
    cols = [P.tickers.index(t) for t in R.TICKERS]
    ok = [i for i, d in enumerate(P.dates) if d < C.CAL_START and i >= 2 and not np.isnan(P.adj[i - 2, cols]).any()]
    out = []
    for h in (1, 2):
        rr = {i: P.adj[i, cols] / P.adj[i - h, cols] - 1 for i in ok}
        avg = sorted(ok, key=lambda i: rr[i].mean())
        used = []
        for i in avg:
            if all(abs(i - u) > h for u in used):
                used.append(i)
            if len(used) == n:
                break
        for i in used:
            out.append((f"hist{h}d_{P.dates[i]}", {t: float(-x) for t, x in zip(R.TICKERS, rr[i])}))
    return out


def stress_set(P, cx):
    scen = cx.S.tail_scen("B4X")                          # TAIL_SCEN + B4X 的 5 组真实联合跌幅（冻结前已知）
    names, shocks, group = [], [], []
    for di, ds in scen:
        names.append(f"eq_{di}_{ds}")
        shocks.append({"IWM": di, "SPY": ds, "QQQ": 1.2 * ds})
        group.append("equity")
    for di, ds in scen:
        names.append(f"cf_{di}_{ds}")
        shocks.append({"IWM": di, "SPY": ds, "QQQ": 1.2 * ds, "TLT": 0.03, "GLD": 0.03, "XLE": 1.5 * ds})
        group.append("corr_fail")
    for di, ds in SHALLOW:
        names.append(f"sh_{di}_{ds}")
        shocks.append({"IWM": di, "SPY": ds, "QQQ": 1.2 * ds})
        group.append("shallow")
    for nm, sh in historical_shocks(P):
        names.append(nm)
        shocks.append(sh)
        group.append("historical")
    return {"names": names, "shocks": shocks, "group": group}


def scen_worst(res):
    """每个情景：逐日收盘账户损失 / 当日收盘权益 的最坏值（负数 = 亏）。"""
    S = np.array(res.scen_rows)
    e = res.equity[:, None]
    return (S / e).min(axis=0)


def run_one(cx, P, tier, basis, slip, cap, modules, alpha, interest=None, stress=None):
    mods = [(build(P, cid), frac) for cid, frac in modules]
    spec = R.b4spec(cx, tier, basis, slip, alpha)
    res = L.run(P, cx.cal, cap, mods, L.COSTS_FOR_SLIP[slip], spec, interest, stress)
    L.reconcile(res)
    return res


def build(P, cid):
    return R.make(P, cid)


def summarize(res, cap):
    m = C.stats(res.dates, res.equity)
    use = max((r["reserved"] + r["etf_mv"]) / r["equity"] for r in res.rows)
    etf = np.mean([r["etf_mv"] / r["equity"] for r in res.rows])
    return {"cagr": m["cagr"], "dd": m["maxdd"], "sharpe": m["sharpe"], "calmar": m["calmar"], "worst_d": m["worst_d"],
            "worst_5d": m["worst_5d"], "worst_m": m["worst_m"], "es975_d": m["es975_d"], "peak_capital_use": float(use),
            "avg_etf_share": float(etf), "rejects": len(res.rejects), "b4_trades": len(res.b4_done), "cuts": int(res.cut),
            "etf_fills": len(res.fills), "interest_total": float(sum(r["interest"] for r in res.rows))}


def boot_idx(n, block, nboot, seed):
    rng = np.random.default_rng(seed)
    nb = -(-n // block)
    st = rng.integers(0, n - block + 1, size=(nboot, nb))
    return (st[:, :, None] + np.arange(block)).reshape(nboot, -1)[:, :n]


def g_d(r, years):
    v = np.cumprod(1 + r, axis=-1)
    g = v[..., -1] ** (1 / years) - 1
    d = -(v / np.maximum.accumulate(v, axis=-1) - 1).min(axis=-1)
    return g, d


def paired_boot(ev_new, ev_base, dates, block=21, nboot=NBOOT, seed=BOOT_SEED):
    rn = np.diff(ev_new) / ev_new[:-1]
    rb = np.diff(ev_base) / ev_base[:-1]
    years = (dates[-1] - dates[0]).days / 365.25
    idx = boot_idx(len(rn), block, nboot, seed)
    gn, dn = g_d(rn[idx], years)
    gb, db = g_d(rb[idx], years)
    dg, dd = gn - gb, dn - db
    og, od = g_d(rn, years)[0] - g_d(rb, years)[0], g_d(rn, years)[1] - g_d(rb, years)[1]
    pg = float(((dg - dg.mean()) >= og).mean())            # H0: Δg ≤ 0；中心化后 ≥ 观测值的比例
    pd_ = float(((dd - dd.mean()) <= od).mean())           # H0: ΔD ≥ 0
    return {"dg_obs": float(og), "dD_obs": float(od), "dg_p05": float(np.percentile(dg, 5)),
            "dD_p95": float(np.percentile(dd, 95)), "p_g": pg, "p_D": pd_, "dual_share": float(((dg >= 0) & (dd <= 0)).mean())}


def holm(ps: dict, alpha=0.05) -> dict:
    items = sorted(ps.items(), key=lambda x: x[1])
    m, out, stop = len(items), {}, False
    for k, (name, p) in enumerate(items):
        rej = (not stop) and p <= alpha / (m - k)
        stop = stop or not rej
        out[name] = rej
    return out


def main(diag: bool = False):
    """diag=True：E2 无候选时，用各机制主规则跑同一矩阵，只作机会成本诊断（产物前缀 combined_diag_），不是候选。"""
    reg = C.registry()
    sa = json.loads((C.OUT / "standalone_summary.json").read_text(encoding="utf-8"))
    sel = dict(sa["selected"])
    if diag:
        sel = {"M1": "M1_126", "M3": "M3_15"}
    pre = "combined_diag_" if diag else "combined_"
    cx = R.ctx()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = stress_set(P, cx)
    rates = R.irx_rates()
    base = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): r
            for r in csv.DictReader((C.OUT / "baseline_metrics.csv").open(encoding="utf-8"))}
    combos = {}
    mods = {"module1": [(sel["M1"], 1.0)] if sel["M1"] else None, "module2": [(sel["M3"], 1.0)] if sel["M3"] else None,
            "both": [(sel["M1"], 0.5), (sel["M3"], 0.5)] if sel["M1"] and sel["M3"] else None}
    for tier in ("B4", "B4X"):
        for mname, spec in mods.items():
            for a in reg["combined"]["alpha"]:
                combos[f"{tier}|{mname}|{a}"] = (tier, None if spec is None else [(c, f * a) for c, f in spec], a)
    cancelled = [k for k, v in combos.items() if v[1] is None]
    rows, scen_rows, att_rows, boots = [], [], [], {}
    fr = list(csv.DictReader((C.OPT / "b7_research/out/reaudit_20260929/frontier_rows.csv").open(encoding="utf-8")))
    import frontier as F                                   # b7 的 compare_to_frontier（F2 = 缩 risk_frac × 收紧上限）
    front = {}
    for r in fr:
        front.setdefault((r["tier"], r["basis"], float(r["slip"]), int(r["capital"])), []).append(
            (float(r["scale"]), float(r["cagr"]), float(r["dd"])))
    base_curves, base_scen = {}, {}
    for cond in cx.conditions():
        res = run_one(cx, P, *cond, [], 0.0, stress=stress)
        base_curves[cond] = res
        base_scen[cond] = scen_worst(res)
        resi = run_one(cx, P, *cond, [], 0.0, interest=rates)
        base_curves[(cond, "int")] = resi
    print("baselines done")
    for name, (tier, spec, a) in combos.items():
        if spec is None:
            continue
        for cond in cx.conditions():
            if cond[0] != tier:
                continue
            b = base_curves[cond]
            res = run_one(cx, P, *cond, spec, a, stress=stress)
            ctl = run_one(cx, P, *cond, [], a, stress=stress)
            resi = run_one(cx, P, *cond, spec, a, interest=rates)
            m, mc, mb = summarize(res, cond[3]), summarize(ctl, cond[3]), summarize(b, cond[3])
            mi, mbi = summarize(resi, cond[3]), summarize(base_curves[(cond, "int")], cond[3])
            assert abs(mb["cagr"] - float(base[cond]["cagr"])) < 1e-12
            sw, cw, bw = scen_worst(res), scen_worst(ctl), base_scen[cond]
            grp = np.array(stress["group"])
            scen_ok = {g: bool(sw[grp == g].min() >= bw[grp == g].min() - 1e-12) for g in ("equity", "corr_fail", "historical")}
            scen_ok["shallow_each"] = bool((sw[grp == "shallow"] >= bw[grp == "shallow"] - 1e-12).all())
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            bt = paired_boot(res.equity, b.equity, res.dates)
            boots[(name, cond)] = bt
            row = {"combo": name, "tier": tier, "basis": cond[1], "slip": cond[2], "capital": cond[3], "alpha": a,
                   **{k: v for k, v in m.items()}, "base_cagr": mb["cagr"], "base_dd": mb["dd"],
                   "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                   "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                   "ctl_cagr": mc["cagr"], "ctl_dd": mc["dd"], "mod_vs_cash_dg_pp": (m["cagr"] - mc["cagr"]) * 100,
                   "mod_vs_cash_dD_pp": (-m["dd"] + mc["dd"]) * 100,
                   "int_cagr": mi["cagr"], "int_dd": mi["dd"], "int_base_cagr": mbi["cagr"], "int_base_dd": mbi["dd"],
                   "int_dual_ok": mi["cagr"] >= mbi["cagr"] and mi["dd"] >= mbi["dd"],
                   "f2_dominated": f2["dominated"], "f2_gap_cagr_pp_same_dd": f2["gap_cagr_pp"],
                   "scen_ok_all": all(scen_ok.values()), **{f"scen_ok_{k}": v for k, v in scen_ok.items()},
                   "worst_scen_equity": float(sw[grp == "equity"].min()), "base_worst_scen_equity": float(bw[grp == "equity"].min()),
                   "worst_scen_shallow": float(sw[grp == "shallow"].min()), "base_worst_scen_shallow": float(bw[grp == "shallow"].min()),
                   "base_worst_d": mb["worst_d"], "base_worst_5d": mb["worst_5d"], "base_es975": mb["es975_d"],
                   "base_peak_capital_use": mb["peak_capital_use"], **{f"boot_{k}": v for k, v in bt.items()}}
            rows.append(row)
            att_rows.append({"combo": name, "tier": tier, "basis": cond[1], "slip": cond[2], "capital": cond[3],
                             "base_cagr": mb["cagr"], "cash_ctl_cagr": mc["cagr"], "combo_cagr": m["cagr"],
                             "shrink_cost_pp": (mc["cagr"] - mb["cagr"]) * 100, "module_add_pp": (m["cagr"] - mc["cagr"]) * 100,
                             "base_dd": mb["dd"], "cash_ctl_dd": mc["dd"], "combo_dd": m["dd"],
                             "etf_pnl_total_pct_cap": float(sum(r["etf_pnl"] for r in res.rows) / cond[3] * 100),
                             "etf_comm_slip_pct_cap": float(sum(r["comm"] + r["slip"] for r in res.rows) / cond[3] * 100),
                             "etf_rejects": len(res.rejects)})
            for nm, g, x, y in zip(stress["names"], stress["group"], sw, bw):
                scen_rows.append({"combo": name, "tier": tier, "basis": cond[1], "slip": cond[2], "capital": cond[3],
                                  "scenario": nm, "group": g, "combo_worst": float(x), "base_worst": float(y)})
        print(name, "done", round(np.median([r["dg_pp"] for r in rows if r["combo"] == name]), 2),
              round(np.median([r["dD_pp"] for r in rows if r["combo"] == name]), 2))
    # 纯新模块 50/50（替代线）：831 窗口，对 B4 同条件
    pure = []
    if sel["M1"] and sel["M3"]:
        win = cx.cal
        for slip, cost in ((0.5, L.BASE), (1.0, L.STRESS)):
            for cap in reg["capitals"]:
                res = L.run(P, win, cap, [(build(P, sel["M1"]), 0.5), (build(P, sel["M3"]), 0.5)], cost)
                L.reconcile(res)
                m = summarize(res, cap)
                for tier in ("B4", "B4X"):
                    for basis in ("readme", "patched"):
                        mb = summarize(base_curves[(tier, basis, slip, cap)], cap)
                        pure.append({"line": "pure_new_50_50", "vs": tier, "basis": basis, "slip": slip, "capital": cap,
                                     "cagr": m["cagr"], "dd": m["dd"], "sharpe": m["sharpe"], "base_cagr": mb["cagr"],
                                     "base_dd": mb["dd"], "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"]})
    # 判定 + 多重比较
    summ = {"registry_sha256": C.sha256(C.REGISTRY), "selected": sel, "cancelled_combos": cancelled,
            "stress_names": stress["names"], "combos": {}}
    pg, pdd = {}, {}
    for name in combos:
        rr = [r for r in rows if r["combo"] == name]
        if not rr:
            continue
        worst_pg = max(boots[(name, (r["tier"], r["basis"], r["slip"], r["capital"]))]["p_g"] for r in rr)
        worst_pd = max(boots[(name, (r["tier"], r["basis"], r["slip"], r["capital"]))]["p_D"] for r in rr)
        pg[name], pdd[name] = worst_pg, worst_pd
        summ["combos"][name] = {
            "n": len(rr), "dual_ok": sum(r["dual_ok"] for r in rr), "int_dual_ok": sum(r["int_dual_ok"] for r in rr),
            "median_dg_pp": float(np.median([r["dg_pp"] for r in rr])), "median_dD_pp": float(np.median([r["dD_pp"] for r in rr])),
            "min_dg_pp": float(min(r["dg_pp"] for r in rr)), "median_mod_vs_cash_dg_pp": float(np.median([r["mod_vs_cash_dg_pp"] for r in rr])),
            "median_mod_vs_cash_dD_pp": float(np.median([r["mod_vs_cash_dD_pp"] for r in rr])),
            "f2_dominated": sum(r["f2_dominated"] for r in rr),
            "median_f2_gap_cagr_pp": float(np.median([r["f2_gap_cagr_pp_same_dd"] for r in rr if r["f2_gap_cagr_pp_same_dd"] is not None]))
            if any(r["f2_gap_cagr_pp_same_dd"] is not None for r in rr) else None,
            "scen_ok_all": sum(r["scen_ok_all"] for r in rr), "worst_p_g": worst_pg, "worst_p_D": worst_pd,
            "median_calmar_ratio": float(np.median([r["calmar"] / (r["base_cagr"] / -r["base_dd"]) - 1 for r in rr])),
            "pass_primary": all(r["dual_ok"] for r in rr), "defensive_only": all(r["dg_pp"] < 0 for r in rr) and
            all(r["dD_pp"] <= 0 for r in rr)}
    summ["holm_g"] = holm(pg)
    summ["holm_D"] = holm(pdd)
    summ["pure_new"] = {"dual_ok": sum(r["dual_ok"] for r in pure), "n": len(pure),
                        "rows": [{k: r[k] for k in ("vs", "basis", "slip", "capital", "cagr", "dd", "base_cagr", "base_dd")} for r in pure[:6]]}
    summ["any_pass"] = any(v["pass_primary"] and v["scen_ok_all"] == v["n"] for v in summ["combos"].values())
    summ["hashes"] = cx.check_hashes()
    summ["diagnostic_only"] = diag
    if rows:
        R.write_csv(C.OUT / f"{pre}metrics.csv", rows)
        R.write_csv(C.OUT / f"{pre}attribution.csv", att_rows)
        R.write_csv(C.OUT / f"{pre}scenario_losses.csv", scen_rows)
    if pure:
        R.write_csv(C.OUT / f"{pre}pure_new_metrics.csv", pure)
    C.write_json(C.OUT / f"{pre}summary.json", summ)
    for k, v in summ["combos"].items():
        print(k, json.dumps({x: (round(y, 3) if isinstance(y, float) else y) for x, y in v.items()}))
    print("any_pass", summ["any_pass"], "pure_new dual_ok", summ["pure_new"]["dual_ok"], "/", len(pure))
