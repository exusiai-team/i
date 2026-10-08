"""X2 运行：PYTHONUTF8=1 .venv/Scripts/python.exe -B x2_run.py  → out/x2_metrics.csv、out/x2_summary.json"""
from __future__ import annotations

import csv
import json
from datetime import date

import numpy as np

import combined as CB
import common as C
import ledger as L
import me_signals as SG
import run_research as R
import x2_hedge as X

HS = {"X2_h50": 0.5, "X2_h100": 1.0}


def up_down_set(P, cx):
    base = CB.stress_set(P, cx)
    names, shocks, group = list(base["names"]), list(base["shocks"]), list(base["group"])
    for di, ds in cx.S.tail_scen("B4X"):
        names.append(f"up_{di}_{ds}")
        shocks.append({"IWM": -di, "SPY": -ds, "QQQ": -1.2 * ds})
        group.append("up")
    cols = [P.tickers.index(t) for t in R.TICKERS]
    ok = [i for i, d in enumerate(P.dates) if d < C.CAL_START and i >= 2 and not np.isnan(P.adj[i - 2, cols]).any()]
    for h in (1, 2):
        rr = {i: P.adj[i, cols] / P.adj[i - h, cols] - 1 for i in ok}
        used = []
        for i in sorted(ok, key=lambda i: -rr[i].mean()):
            if all(abs(i - u) > h for u in used):
                used.append(i)
            if len(used) == 5:
                break
        for i in used:
            names.append(f"histup{h}d_{P.dates[i]}")
            shocks.append({t: float(-x) for t, x in zip(R.TICKERS, rr[i])})
            group.append("hist_up")
    return {"names": names, "shocks": shocks, "group": group}


def main():
    cx = R.ctx()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = up_down_set(P, cx)
    grp = np.array(stress["group"])
    dtabs = {}
    for tier in ("B4", "B4X"):
        tr = [x for b in ("readme", "patched") for s in (0.5, 1.0) for x in cx.trades(tier, b, s)]
        dtabs[tier] = X.delta_table(tr)
        print(tier, "deltas", len(dtabs[tier]))
    fr = list(csv.DictReader((C.OPT / "b7_research/out/reaudit_20260929/frontier_rows.csv").open(encoding="utf-8")))
    front = {}
    for r in fr:
        front.setdefault((r["tier"], r["basis"], float(r["slip"]), int(r["capital"])), []).append(
            (float(r["scale"]), float(r["cagr"]), float(r["dd"])))
    import frontier as F
    rows = []
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        b = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], R.b4spec(cx, tier, basis, slip), stress=stress)
        L.reconcile(b)
        mb = CB.summarize(b, cap)
        bw = CB.scen_worst(b)
        for name, h in HS.items():
            comm, ticks = X.COST[slip]
            hs = L.HedgeSpec(h, dtabs[tier], comm, ticks)
            r = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], R.b4spec(cx, tier, basis, slip), stress=stress, hedge=hs)
            L.reconcile(r)
            m = CB.summarize(r, cap)
            sw = CB.scen_worst(r)
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            hp = np.array([x["hedge_pnl"] for x in r.rows])
            rows.append({"cand": name, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                         "cagr": m["cagr"], "dd": m["dd"], "calmar": m["calmar"], "sharpe": m["sharpe"],
                         "base_cagr": mb["cagr"], "base_dd": mb["dd"], "base_calmar": mb["calmar"],
                         "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                         "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                         "worst_d": m["worst_d"], "base_worst_d": mb["worst_d"], "worst_5d": m["worst_5d"],
                         "base_worst_5d": mb["worst_5d"], "es975": m["es975_d"], "base_es975": mb["es975_d"],
                         "worst_set": float(sw.min()), "base_worst_set": float(bw.min()),
                         "worst_up": float(sw[np.isin(grp, ["up", "hist_up"])].min()),
                         "worst_down_eq": float(sw[grp == "equity"].min()), "base_worst_down_eq": float(bw[grp == "equity"].min()),
                         "worst_shallow": float(sw[grp == "shallow"].min()), "base_worst_shallow": float(bw[grp == "shallow"].min()),
                         "shallow_each_ok": bool((sw[grp == "shallow"] >= bw[grp == "shallow"] - 1e-12).all()),
                         "hedge_pnl_total_pct_cap": float(hp.sum() / cap * 100),
                         "hedge_cost_total_pct_cap": float(sum(x["hedge_cost"] for x in r.rows) / cap * 100),
                         "margin_cut_days": sum(1 for x in r.rejects if x[1] == "hedge_margin_cut"),
                         "avg_contracts_iwm": float(np.mean([abs(x["hedge_iwm"]) for x in r.rows])),
                         "f2_dominated": f2["dominated"], "f2_gap_cagr_pp": f2["gap_cagr_pp"], "f2_gap_dd_pp": f2["gap_dd_pp"]})
            print(cond, name, f"{m['cagr']*100:.1f}/{m['dd']*100:.2f} vs {mb['cagr']*100:.1f}/{mb['dd']*100:.2f}",
                  f"hedge {hp.sum()/cap*100:.1f}% cuts {rows[-1]['margin_cut_days']}")
    R.write_csv(C.OUT / "x2_metrics.csv", rows)
    summ = {}
    for name in HS:
        for tier in ("B4", "B4X"):
            rr = [r for r in rows if r["cand"] == name and r["tier"] == tier]
            summ[f"{name}|{tier}"] = {
                "dual_ok": sum(r["dual_ok"] for r in rr), "median_dg_pp": float(np.median([r["dg_pp"] for r in rr])),
                "median_dD_pp": float(np.median([r["dD_pp"] for r in rr])),
                "median_calmar_ratio": float(np.median([r["calmar"] / r["base_calmar"] - 1 for r in rr])),
                "calmar_up": sum(r["calmar"] > r["base_calmar"] for r in rr),
                "set_worst_ok": sum(r["worst_set"] >= r["base_worst_set"] - 1e-12 for r in rr),
                "shallow_ok": sum(r["shallow_each_ok"] for r in rr),
                "f2_dominated": sum(r["f2_dominated"] for r in rr),
                "median_f2_gap_cagr_pp": float(np.median([r["f2_gap_cagr_pp"] for r in rr if r["f2_gap_cagr_pp"] is not None]))
                if any(r["f2_gap_cagr_pp"] is not None for r in rr) else None,
                "median_hedge_pnl_pct": float(np.median([r["hedge_pnl_total_pct_cap"] for r in rr]))}
    summ["hashes"] = cx.check_hashes()
    C.write_json(C.OUT / "x2_summary.json", summ)
    for k, v in summ.items():
        print(k, v)


if __name__ == "__main__":
    main()
