"""Re-screen all existing candidate result files by Calmar = CAGR/|maxDD|. Reads only; writes calmar_all.csv, summary.csv here."""
from pathlib import Path
import pandas as pd, numpy as np
OPT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
R = lambda p: pd.read_csv(OPT / p)
KEY = ["basis", "slip", "capital"]

b4 = R("b5_sizing/out/b4_base.csv")[KEY + ["cagr", "dd"]]
b3 = R("b4_streams/out/baseline_b3.csv").rename(columns={"cap": "capital"})[KEY + ["cagr", "dd"]]
b2 = R("b3/out/b3_vs_b2.csv"); b2 = b2[b2.tier == "B2"][KEY + ["cagr", "dd"]]
BASE = {"B2": b2, "B3": b3, "B4": b4}

parts = []
def add(source, base, df, cand, cap="capital", cagr="cagr", dd="dd", bcagr=None, bdd=None, dcagr=None, ddd=None, mode=None, basis="readme"):
    d = pd.DataFrame()
    d["cand"] = cand
    d["basis"] = df["basis"].values if "basis" in df else basis
    d["slip"] = df["slip"].values
    d["capital"] = df[cap].values
    d["mode"] = df[mode].values if mode else "-"
    if cagr:
        d["cagr"] = df[cagr].values; d["dd"] = df[dd].values
    if bcagr:
        d["base_cagr"] = df[bcagr].values; d["base_dd"] = df[bdd].values
    else:
        bt = BASE[base] if isinstance(base, str) else base
        d = d.merge(bt.rename(columns={"cagr": "base_cagr", "dd": "base_dd"}), on=KEY, how="left")
    if dcagr:
        d["cagr"] = d["base_cagr"] + df[dcagr].values / 100; d["dd"] = d["base_dd"] + df[ddd].values / 100
    d["source"] = source; d["base_tier"] = base if isinstance(base, str) else "B2"
    parts.append(d)

# ---- B2-era (baseline B2 in-file; mode = legacy/current_equity; no 'patched' basis) ----
x = R("b2_overlap_frontier/results.csv"); add("b2_overlap_frontier/results", "B2", x, "ovl_" + x.rule, bcagr="base_cagr", bdd="base_dd", mode="sizing_mode")
x = R("b2_overlap_frontier/inverse.csv"); add("b2_overlap_frontier/inverse", "B2", x, "ovl_" + x.rule, bcagr="base_cagr", bdd="base_dd", mode="sizing_mode")
x = R("b2_overlap_frontier/tail_budget.csv"); x = x[x.cfg != "b2_tailcap"]; add("b2_overlap_frontier/tail_budget", "B2", x, "tb_" + x.cfg, bcagr="base_cagr", bdd="base_dd", mode="sizing_mode")
x = R("b2_overlap_frontier/cap_grid.csv"); add("b2_overlap_frontier/cap_grid", "B2", x, "capgrid_cap" + x.cap.astype(str) + "_k" + x.k.astype(str), bcagr="base_cagr", bdd="base_dd", mode="sizing_mode")
tb = R("b2_overlap_frontier/tail_budget.csv"); tb0 = tb[tb.cfg == "b2_tailcap"][["capital", "slip", "sizing_mode", "cagr", "dd"]].rename(columns={"sizing_mode": "mode", "cagr": "base_cagr", "dd": "base_dd"})
x = R("b2_overlap_frontier/tail_budget_k.csv").merge(tb0, on=["capital", "slip", "mode"])
x["cagr"] = x.base_cagr + x.dcagr / 100; x["dd"] = x.base_dd + x.ddd / 100
add("b2_overlap_frontier/tail_budget_k", "B2", x, "tbk_k" + x.k.astype(str), bcagr="base_cagr", bdd="base_dd", mode="mode")
# ---- B2 x k with B3 caps ----
x = R("b3/out/k_grid.csv"); add("b3/k_grid", "B2", x, "b3k_k" + x.k.astype(str), bcagr="base_cagr", bdd="base_dd")
# ---- B3-based ----
x = R("b3x/out/tilt.csv"); add("b3x/tilt", "B3", x, "b3x_" + x.cand, bcagr="b3_cagr", bdd="b3_dd")
x = R("b3x/out/alloc_scaled.csv"); add("b3x/alloc_scaled", "B3", x, "b3x_" + x.cand, cagr=None, dcagr="dcagr", ddd="ddd")
x = R("b4_volscaled/k_grid.csv"); add("b4_volscaled", "B3", x, "volscaled_k" + x.k.astype(str), bcagr="b3_cagr", bdd="b3_dd")
x = R("b4_streams/out/candidates_rows.csv"); add("b4_streams", "B3", x, "streams_" + x["name"] + "_w" + x.w.astype(str) + "_first" + x["first"].astype(str), cap="cap", bcagr=None) if False else None
x = R("b4_streams/out/candidates_rows.csv"); add("b4_streams", "B3", x, "streams_" + x["name"] + "_w" + x.w.astype(str) + "_first" + x["first"].astype(str), cap="cap")
x = R("b4_hedge/grid.csv"); add("b4_hedge", "B3", x, "hedge_" + x.sym + "_m" + x.m.astype(str) + "_p" + x.p.astype(str) + "_k" + x.k.astype(str), cap="cap")
x = R("b4_factors/out/tilt.csv"); add("b4_factors", "B3", x, "fac_" + x.factor + "_" + x.variant, bcagr="b3_cagr", bdd="b3_dd")
x = R("b4_wing/merge.csv"); add("b4_wing", "B3", x, "wing_" + x.cand, cagr=None, dcagr="dcagr", ddd="ddd")
# ---- B4-based ----
x = R("b5_fillers/out/rows.csv"); add("b5_fillers", "B4", x, "fill_" + x["name"], cap="cap")
x = R("b5_fillers/out/rows_combo.csv"); add("b5_fillers/combo", "B4", x, "fillcombo_" + x["name"], cap="cap")
x = R("b5_sizing/out/candidates_12.csv"); add("b5_sizing", "B4", x, "size_" + x.cand)
x = R("b5_sizing/out/family.csv"); add("b5_sizing/family(B4xk, caps)", "B4", x, "b4family_k" + x.k.astype(str))
x = R("b5_dd/out/mon2.csv"); add("b5_dd/mon2", "B4", x, "mon2_" + x.cand, cagr=None, dcagr="dcagr", ddd="ddd")
# tier references
for t, df in (("B2", b2), ("B3", b3)):
    add("tier_ref", "B4", df.assign(cand=t), df.assign(cand=t).cand, cagr="cagr", dd="dd")
# own pure-leverage references
lv = pd.read_csv(HERE / "leverage.csv")
lv = lv[lv.k != 1.0] if False else lv
for mode in ("caps", "nocaps"):
    y = lv[lv["mode"] == mode]
    add(f"b6_leverage_{mode}", "B4", y, "b4x_" + mode + "_k" + y.k.astype(str))

A = pd.concat(parts, ignore_index=True).dropna(subset=["cagr", "dd"])
A["calmar"] = A.cagr / A.dd.abs(); A["base_calmar"] = A.base_cagr / A.base_dd.abs()
A["ratio_vs_base"] = A.calmar / A.base_calmar
b4c = b4.assign(b4_cagr=b4.cagr, b4_dd=b4.dd, b4_calmar=b4.cagr / b4.dd.abs())[KEY + ["b4_cagr", "b4_dd", "b4_calmar"]]
A = A.merge(b4c, on=KEY, how="left")
A["ratio_vs_b4"] = A.calmar / A.b4_calmar
A["dcagr_vs_b4_pp"] = (A.cagr - A.b4_cagr) * 100; A["ddd_vs_b4_pp"] = (A.dd - A.b4_dd) * 100   # ddd>0 = shallower
A["b2_era_compare_flag"] = A.source.str.startswith("b2_overlap")
A.to_csv(HERE / "calmar_all.csv", index=False)

g = A.groupby(["source", "cand", "base_tier"])
S = g.agg(n_cond=("calmar", "size"), n_above_B4=("ratio_vs_b4", lambda s: int((s > 1).sum())),
          med_ratio_vs_b4=("ratio_vs_b4", "median"), min_ratio_vs_b4=("ratio_vs_b4", "min"),
          med_ratio_vs_base=("ratio_vs_base", "median"), n_above_base=("ratio_vs_base", lambda s: int((s > 1).sum())),
          med_dCAGR_pp=("dcagr_vs_b4_pp", "median"), med_dDD_pp=("ddd_vs_b4_pp", "median"),
          med_cagr=("cagr", "median"), med_dd=("dd", "median"), med_calmar=("calmar", "median")).reset_index()
S["promising"] = (S.n_cond >= 12) & (S.n_above_B4 >= 10) & (S.med_ratio_vs_b4 >= 1.10)
S = S.sort_values("med_ratio_vs_b4", ascending=False)
S.to_csv(HERE / "summary.csv", index=False)
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30); pd.set_option("display.max_rows", 100)
print(len(A), S.n_cond.value_counts().to_dict())
print(S.head(40).round(3).to_string())
print(S[S.promising].round(3).to_string())
