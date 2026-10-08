"""方向 5 入口：叠加保护腿到 baseline_daily.parquet 的 24 条基线曲线上，报告 12 条件指标与逐周最坏对照。"""
import json
import statistics as st
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protection as pr
from evaluate import OUT, gl, B, baseline_rows
import selection as sel


def calmar_dd(eq, capital):
    v = np.concatenate([[capital], eq])
    yrs = None
    return v


def main():
    off = gl.Offline()
    daily = pl.read_parquet(OUT / "baseline_daily.parquet")
    base = baseline_rows()
    books = {s: sel.load_iwm_book(off, s) for s in gl.SLIPS}
    res = {}
    for name, (win, otm) in pr.VARIANTS.items():
        prot = {s: pr.gen(books[s], win, otm) for s in gl.SLIPS}
        rows = []
        for (tier, basis, slip, cap), r0 in base.items():
            d = daily.filter((pl.col("tier") == tier) & (pl.col("basis") == basis) & (pl.col("slip") == slip)
                             & (pl.col("capital") == cap)).sort("date")
            eq, per = pr.overlay(d["date"].to_list(), d["equity"].to_numpy(), prot[slip], cap)
            rep = off.report(pl.DataFrame({"date": d["date"], "equity": eq / cap, "util": d["util"]}))
            worst_wk = float(min(sum(x[2] for x in per if x[0].isocalendar()[:2] == k) for k in {x[0].isocalendar()[:2] for x in per}))
            rows.append({"tier": tier, "basis": basis, "slip": slip, "capital": cap, "cagr": float(rep["cagr"]),
                         "dd": float(rep["dd"]), "premium_net_pct_of_cap": sum(x[2] for x in per) / cap * 100,
                         "puts_bought": len(per), "base_cagr": r0["cagr"], "base_dd": r0["dd"]})
        summ = {}
        for tier in B.TIERS:
            rr = [r for r in rows if r["tier"] == tier]
            dc = [(r["cagr"] - r["base_cagr"]) * 100 for r in rr]
            dd = [(-r["dd"] + r["base_dd"]) * 100 for r in rr]
            cal = [(r["cagr"] / -r["dd"]) / (r["base_cagr"] / -r["base_dd"]) - 1 for r in rr]
            summ[tier] = {"median_dcagr_pp": st.median(dc), "median_ddd_pp": st.median(dd), "median_dcalmar": st.median(cal),
                          "calmar_improved": sum(x > 0 for x in cal), "dd_shallower": sum(x < 0 for x in dd),
                          "median_net_pnl_pct_cap": st.median(r["premium_net_pct_of_cap"] for r in rr)}
        res[name] = {"window": win, "otm": otm, "summary": summ}
        print(name, win, otm, json.dumps({t: {k: round(v, 3) for k, v in s.items()} for t, s in summ.items()}))
        pl.DataFrame(rows).write_csv(OUT / f"cand_prot_{name}.csv")
    (OUT / "cand_protection.json").write_text(json.dumps(res, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
