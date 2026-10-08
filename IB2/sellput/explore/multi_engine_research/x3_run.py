"""X3 分时仓运行（预注册见 explore_registry.json）：PYTHONUTF8=1 .venv/Scripts/python.exe -B x3_run.py
→ out/x3_metrics.csv、out/x3_summary.json"""
from __future__ import annotations

import csv
from datetime import date

import numpy as np

import combined as CB
import common as C
import ledger as L
import me_signals as SG
import run_research as R

VARIANTS = {"X3_spy": False, "X3_basket": True}


def main(variants=VARIANTS, tag="x3"):
    cx = R.ctx()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = CB.stress_set(P, cx)
    grp = np.array(stress["group"])
    fr = list(csv.DictReader((C.OPT / "b7_research/out/reaudit_20260929/frontier_rows.csv").open(encoding="utf-8")))
    front = {}
    for r in fr:
        front.setdefault((r["tier"], r["basis"], float(r["slip"]), int(r["capital"])), []).append(
            (float(r["scale"]), float(r["cagr"]), float(r["dd"])))
    import frontier as F
    rows = []
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        cost = L.COSTS_FOR_SLIP[slip]
        b = L.run(P, cx.cal, cap, (), cost, R.b4spec(cx, tier, basis, slip), stress=stress)
        mb, bw = CB.summarize(b, cap), CB.scen_worst(b)
        for name, basket in variants.items():
            mod = L.TuWeSleeve(P, basket, name)
            r = L.run(P, cx.cal, cap, [(mod, 1.0)], cost, R.b4spec(cx, tier, basis, slip), stress=stress)
            L.reconcile(r)
            m, sw = CB.summarize(r, cap), CB.scen_worst(r)
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            bt = CB.paired_boot(r.equity, b.equity, r.dates)
            e = r.equity
            ep = np.concatenate([[cap], e[:-1]])
            sl = np.array([x["etf_pnl"] for x in r.rows]) / ep
            held = np.array([x["etf_mv"] / x["equity"] for x in r.rows])
            rows.append({"cand": name, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                         "cagr": m["cagr"], "dd": m["dd"], "calmar": m["calmar"], "sharpe": m["sharpe"],
                         "base_cagr": mb["cagr"], "base_dd": mb["dd"], "base_calmar": mb["calmar"],
                         "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                         "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                         "worst_d": m["worst_d"], "base_worst_d": mb["worst_d"], "worst_5d": m["worst_5d"],
                         "base_worst_5d": mb["worst_5d"], "es975": m["es975_d"], "base_es975": mb["es975_d"],
                         "peak_capital_use": m["peak_capital_use"], "base_peak_capital_use": mb["peak_capital_use"],
                         "scen_set_ok": bool(sw[grp != "shallow"].min() >= bw[grp != "shallow"].min() - 1e-12),
                         "shallow_each_ok": bool((sw[grp == "shallow"] >= bw[grp == "shallow"] - 1e-12).all()),
                         "sleeve_ret_sum_pct": float(sl.sum() * 100), "sleeve_avg_share_when_on": float(held[held > 0].mean()) if (held > 0).any() else 0.0,
                         "sleeve_days_on": int((held > 0).sum()), "rejects": m["rejects"],
                         "b4_trades": m["b4_trades"], "base_b4_trades": mb["b4_trades"],
                         "f2_dominated": f2["dominated"], "f2_gap_cagr_pp": f2["gap_cagr_pp"],
                         **{f"boot_{k}": v for k, v in bt.items()}})
            print(cond, name, f"{m['cagr']*100:.1f}/{m['dd']*100:.2f} vs {mb['cagr']*100:.1f}/{mb['dd']*100:.2f}",
                  f"sleeve {sl.sum()*100:.1f}% on {int((held>0).sum())}d")
    R.write_csv(C.OUT / f"{tag}_metrics.csv", rows)
    summ = {}
    for name in variants:
        for tier in ("B4", "B4X"):
            rr = [r for r in rows if r["cand"] == name and r["tier"] == tier]
            summ[f"{name}|{tier}"] = {
                "dual_ok": sum(r["dual_ok"] for r in rr), "median_dg_pp": float(np.median([r["dg_pp"] for r in rr])),
                "min_dg_pp": float(min(r["dg_pp"] for r in rr)),
                "median_dD_pp": float(np.median([r["dD_pp"] for r in rr])), "max_dD_pp": float(max(r["dD_pp"] for r in rr)),
                "calmar_up": sum(r["calmar"] > r["base_calmar"] for r in rr),
                "scen_set_ok": sum(r["scen_set_ok"] for r in rr), "shallow_ok": sum(r["shallow_each_ok"] for r in rr),
                "worst_d_not_worse": sum(r["worst_d"] >= r["base_worst_d"] - 1e-12 for r in rr),
                "worst_5d_not_worse": sum(r["worst_5d"] >= r["base_worst_5d"] - 1e-12 for r in rr),
                "es_not_worse": sum(r["es975"] >= r["base_es975"] - 1e-12 for r in rr),
                "f2_dominated": sum(r["f2_dominated"] for r in rr),
                "median_boot_dual_share": float(np.median([r["boot_dual_share"] for r in rr])),
                "worst_p_g": max(r["boot_p_g"] for r in rr), "worst_p_D": max(r["boot_p_D"] for r in rr),
                "median_sleeve_ret_sum_pct": float(np.median([r["sleeve_ret_sum_pct"] for r in rr]))}
    summ["hashes"] = cx.check_hashes()
    C.write_json(C.OUT / f"{tag}_summary.json", summ)
    for k, v in summ.items():
        print(k, v)


if __name__ == "__main__":
    main()
