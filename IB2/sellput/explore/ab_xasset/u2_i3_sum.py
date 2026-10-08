"""u2_i3 汇总：读 out/u2_i3_<x>.csv，每个 (档位, 变体) 与同档基线（及可选对照）按 6 个条件配对，打印 $25k slip 0.5 点值与双优 / Calmar 计数。
用法：python u2_i3_sum.py a [ctl 变体名模板]  例：python u2_i3_sum.py a
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl

import common as C

TOL = 0.0025


def pair(df: pl.DataFrame, tier, var, ref="base", ref_fn=None):
    c = df.filter((pl.col("tier") == tier) & (pl.col("var") == var))
    rv = ref_fn(var) if ref_fn else ref
    b = df.filter((pl.col("tier") == tier) & (pl.col("var") == rv))
    j = c.join(b, on=["slip", "capital"], suffix="_b")
    if j.is_empty():
        return None
    dual = int(((j["cagr"] >= j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
    dual_tol = int(((j["cagr"] >= j["cagr_b"]) & (j["dd"] >= j["dd_b"] - TOL)).sum())      # 回撤容差 0.25pp（整数张路径噪声）
    ex = {}
    if "scen_worst_deep" in j.columns:
        ex = dict(scen_deep_worse_pp=float((j["scen_worst_deep_b"] - j["scen_worst_deep"]).max() * 100),
                  scen_shallow_worse_pp=float((j["scen_worst_shallow_b"] - j["scen_worst_shallow"]).max() * 100))
    cu = int((j["calmar"] > j["calmar_b"]).sum())
    dc = (j["calmar"] / j["calmar_b"] - 1).median()
    m = j.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
    return dict(tier=tier, var=var, ref=rv, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], cagr_b=m["cagr_b"], dd_b=m["dd_b"],
                calmar_b=m["calmar_b"], dual=dual, dual_tol=dual_tol, **ex, cal_up=cu, dcal_med=float(dc), n=j.height,
                dg_med=float((j["cagr"] - j["cagr_b"]).median() * 100), dg_min=float((j["cagr"] - j["cagr_b"]).min() * 100),
                dd_med=float((j["dd"] - j["dd_b"]).median() * 100), dd_min=float((j["dd"] - j["dd_b"]).min() * 100))


def show(rows):
    pl.Config.set_tbl_rows(400)
    pl.Config.set_tbl_width_chars(250)
    d = pl.DataFrame([r for r in rows if r])
    print(d.with_columns([(pl.col(c) * 100).round(1) for c in ("cagr", "dd", "cagr_b", "dd_b")]).with_columns(pl.col(pl.Float64).round(2)))
    return d


if __name__ == "__main__":
    df = pl.read_csv(C.OUT / f"u2_i3_{sys.argv[1]}.csv")
    rows = [pair(df, t, v) for t in df["tier"].unique(maintain_order=True) for v in df["var"].unique(maintain_order=True) if v != "base"]
    show(rows)


def line(r, extra=""):
    s = (f"{r['var']:16s} {r['cagr']*100:6.1f}/{r['dd']*100:6.1f} cal {r['calmar']:5.2f} | dual {r['dual']}/6 tol {r['dual_tol']}/6 calUp {r['cal_up']}/6 "
         f"dg {r['dg_med']:+.1f} (min {r['dg_min']:+.1f}) dDD {r['dd_med']:+.2f} (min {r['dd_min']:+.2f}) dCal {r['dcal_med']*100:+.0f}%")
    if "scen_deep_worse_pp" in r:
        s += f" | scen worse deep {r['scen_deep_worse_pp']:+.2f} shallow {r['scen_shallow_worse_pp']:+.2f}pp"
    return s + extra


def tier_report(df, tiers, vars_, ref_fn=None):
    for t in tiers:
        b = df.filter((pl.col("tier") == t) & (pl.col("var") == "base") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        print(f"== {t} base {b['cagr']*100:.1f}/{b['dd']*100:.1f} cal {b['calmar']:.2f}")
        for v in vars_:
            r = pair(df, t, v, ref_fn=ref_fn)
            if r:
                print(line(r))
