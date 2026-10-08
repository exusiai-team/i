"""方向 5 补测：预算敏感性（0.25% / 0.5% / 1% / 2%）与基线最大回撤区间内保护腿的损益拆解。"""
import json
import statistics as st
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protection as pr
import selection as sel
from evaluate import OUT, B, baseline_rows, gl


def main():
    off = gl.Offline()
    daily = pl.read_parquet(OUT / "baseline_daily.parquet")
    base = baseline_rows()
    books = {s: sel.load_iwm_book(off, s) for s in gl.SLIPS}
    prot = {n: {s: pr.gen(books[s], w, o) for s in gl.SLIPS} for n, (w, o) in pr.VARIANTS.items()}
    out = {"sensitivity": {}, "dd_window": {}}
    for budget in (0.0025, 0.005, 0.01, 0.02):
        pr.BUDGET = budget
        for name in pr.VARIANTS:
            cal, dd_ok, dc = {}, {}, {}
            for tier in B.TIERS:
                c, dd, cg = [], [], []
                for (t, basis, slip, cap), r0 in base.items():
                    if t != tier:
                        continue
                    d = daily.filter((pl.col("tier") == t) & (pl.col("basis") == basis) & (pl.col("slip") == slip)
                                     & (pl.col("capital") == cap)).sort("date")
                    eq, _ = pr.overlay(d["date"].to_list(), d["equity"].to_numpy(), prot[name][slip], cap)
                    rep = off.report(pl.DataFrame({"date": d["date"], "equity": eq / cap, "util": d["util"]}))
                    c.append((rep["cagr"] / -rep["dd"]) / (r0["cagr"] / -r0["dd"]) - 1)
                    dd.append((-rep["dd"] + r0["dd"]) * 100)
                    cg.append((rep["cagr"] - r0["cagr"]) * 100)
                cal[tier] = round(st.median(c), 4)
                dd_ok[tier] = sum(x < 0 for x in dd)
                dc[tier] = round(st.median(cg), 2)
            out["sensitivity"][f"{name}@{budget}"] = {"median_dcalmar": cal, "dd_shallower_conditions": dd_ok, "median_dcagr_pp": dc}
            print(name, budget, cal, dd_ok, dc)
    # 基线最大回撤区间（README 口径 $25k slip 0.5）内保护腿累计损益 / 全样本累计损益，1% 预算
    pr.BUDGET = 0.01
    for tier in B.TIERS:
        d = daily.filter((pl.col("tier") == tier) & (pl.col("basis") == "readme") & (pl.col("slip") == 0.5)
                         & (pl.col("capital") == 25000)).sort("date")
        v = d["equity"].to_numpy(); dates = d["date"].to_list()
        peak = np.maximum.accumulate(v); ddv = v / peak - 1
        t_i = int(ddv.argmin()); p_i = int(v[:t_i + 1].argmax())
        for name in pr.VARIANTS:
            tr = prot[name][0.5]
            eq, per = pr.overlay(dates, v, tr, 25000)
            inside = sum(x[2] for x in per if dates[p_i] <= x[0] <= dates[t_i])
            total = sum(x[2] for x in per)
            out["dd_window"][f"{tier}|{name}"] = {"peak": str(dates[p_i]), "trough": str(dates[t_i]), "base_dd": float(ddv[t_i]),
                                                 "overlay_pnl_in_window": inside, "overlay_pnl_total": total, "puts_in_window": sum(1 for x in per if dates[p_i] <= x[0] <= dates[t_i])}
            print(tier, name, dates[p_i], dates[t_i], round(ddv[t_i], 4), "in-window", round(inside), "total", round(total))
    (OUT / "cand_protection2.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
