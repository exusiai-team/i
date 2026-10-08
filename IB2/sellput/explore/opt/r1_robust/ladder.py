"""R1-3：行权价阶梯族（预注册，看结果前写死），6 个条件（3 资金 × 2 slip，README 日历）× 邻域 80 次。

选法：邻域 IS Calmar 中位在 6 个条件的平均最高者；全段与 REP 只报告。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B ladder.py
"""
from __future__ import annotations

from multiprocessing import Pool

import polars as pl

from candidates import _ladder

COND = [(c, s) for c in (25_000, 100_000, 1_000_000) for s in (0.5, 1.0)]
NDRAW = 80


def _ladder_w(defs, w, name, parts):
    """parts: [(key, value, share)]，key = 'delta' 或 'width'。"""
    d2, w2 = dict(defs), {}
    for k, v in w.items():
        if k != name:
            w2[k] = v
            continue
        for key, val, share in parts:
            n = f"{name}@{key[0]}{val}"
            d2[n] = {**defs[name], key: val}
            w2[n] = v * share
    return d2, w2


def fam():
    from lib import tier_defs
    d, w = tier_defs("B4")
    third = 1 / 3
    F = {"B4": (d, w)}
    F["L1_fri1w4_d15/20/25"] = _ladder(d, w, "iwm_fri1_w4")
    F["L2_fri1w4_d15/20/25_121"] = _ladder_w(d, w, "iwm_fri1_w4", [("delta", 0.15, .25), ("delta", 0.20, .5), ("delta", 0.25, .25)])
    F["L3_fri1w4_d20/25"] = _ladder(d, w, "iwm_fri1_w4", (0.20, 0.25))
    F["L4_fri1w4_d15/20"] = _ladder(d, w, "iwm_fri1_w4", (0.15, 0.20))
    F["L5_L1+fri2_d15/20/25"] = _ladder(*F["L1_fri1w4_d15/20/25"], "iwm_fri2")
    F["L6_L1+fri1_d15/20/25"] = _ladder(*F["L1_fri1w4_d15/20/25"], "iwm_fri1")
    F["L7_fri1w4_w2/4/8"] = _ladder_w(d, w, "iwm_fri1_w4", [("width", x, third) for x in (0.02, 0.04, 0.08)])
    F["L8_L1+mon1w4_121"] = _ladder_w(*F["L1_fri1w4_d15/20/25"], "iwm_mon1_w4",
                                      [("delta", 0.15, .25), ("delta", 0.20, .5), ("delta", 0.25, .25)])
    return F


def job(args):
    from robust import neighbourhood, summarise
    name, (defs, w), cap, slip = args
    p, nb = neighbourhood(defs, w, slip, cap, n=NDRAW)
    return dict(cand=name, capital=cap, slip=slip, **summarise(p, nb))


def main():
    from lib import OUT
    F = fam()
    J = [(n, x, c, s) for n, x in F.items() for c, s in COND]
    with Pool(8) as pool:
        rows = list(pool.imap(job, J))
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "ladder.csv")
    b = df.filter(pl.col("cand") == "B4").select("capital", "slip", *[pl.col(c).alias("b_" + c) for c in
                                                                    ("cagr", "dd", "nb_calmar_med", "nb_IS_calmar_med", "nb_dd_p10")])
    x = df.join(b, on=["capital", "slip"])
    g = (x.group_by("cand", maintain_order=True)
         .agg(pl.col("nb_IS_calmar_med").mean().round(2).alias("score_IS"),
              ((pl.col("nb_IS_calmar_med") > pl.col("b_nb_IS_calmar_med")).sum()).alias("n_IS_better"),
              pl.col("nb_calmar_med").mean().round(2).alias("nb_cal"),
              ((pl.col("nb_calmar_med") > pl.col("b_nb_calmar_med")).sum()).alias("n_nb_better"),
              pl.col("nb_dd_p10").mean().round(4).alias("nb_dd_p10"),
              pl.col("nb_REP_med").mean().round(2).alias("nb_REP"),
              ((pl.col("cagr") - pl.col("b_cagr")) * 100).median().round(1).alias("pt_dcagr"),
              ((pl.col("dd") - pl.col("b_dd")) * 100).median().round(2).alias("pt_ddd"),
              ((pl.col("cagr") >= pl.col("b_cagr") - 0.05) & (pl.col("dd") >= pl.col("b_dd") - 0.005)).sum().alias("n_pt_ok"),
              ((pl.col("cagr") > pl.col("b_cagr")) & (pl.col("dd") > pl.col("b_dd"))).sum().alias("n_pt_dual"))
         .sort("score_IS", descending=True))
    with pl.Config(tbl_rows=20, tbl_width_chars=220, tbl_cols=12):
        print(g)


if __name__ == "__main__":
    main()
