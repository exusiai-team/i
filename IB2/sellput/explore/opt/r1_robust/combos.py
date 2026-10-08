"""R1-5：阶梯 L2 之上的组合 + 按比例分摊预算，邻域 80 次 × 6 个条件（预注册，看结果前写死）。

用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B combos.py
"""
from __future__ import annotations

from multiprocessing import Pool

import numpy as np
import polars as pl

from candidates import _drop, _mod
from ladder import _ladder_w

COND = [(c, s) for c in (25_000, 100_000, 1_000_000) for s in (0.5, 1.0)]
NDRAW = 80
L121 = [("delta", 0.15, .25), ("delta", 0.20, .5), ("delta", 0.25, .25)]


def fam():
    from lib import tier_defs
    d, w = tier_defs("B4")
    L2 = _ladder_w(d, w, "iwm_fri1_w4", L121)
    F = {"B4": (d, w, "order"), "L2": (*L2, "order"), "B4_prorata": (d, w, "prorata"), "L2_prorata": (*L2, "prorata")}
    F["L2+mon2"] = (*_ladder_w(*L2, "iwm_mon2", L121), "order")
    F["L2+mon2_w124"] = (*_ladder_w(*L2, "iwm_mon2", [("width", 0.01, .25), ("width", 0.02, .5), ("width", 0.04, .25)]), "order")
    F["L2+thu6_tp0.2"] = (*_mod(*L2, "spy_thu6", tp=0.2), "order")
    F["L2+fri2_w0.02"] = (*_mod(*L2, "iwm_fri2", width=0.02), "order")
    F["L2+mon1w4"] = (*_ladder_w(*L2, "iwm_mon1_w4", L121), "order")
    F["L2-spy_fri1_w"] = (*_drop(*L2, "spy_fri1_w"), "order")
    return F


def job(args):
    import robust
    from lib import S, metrics, trades, CAL, SPOT
    import tail
    from prorata import portfolio_prorata
    name, (defs, w, mode), cap, slip = args
    res = []
    for wi, k in robust.draws(w, NDRAW):
        tr, sym = trades(defs, wi, slip)
        caps = robust.scale_caps(S.TAIL_CAP["B4"], k)
        f = tail.portfolio_tail if mode == "order" else portfolio_prorata
        eq, done, cut = f(tr, CAL, 0.1, cap, SPOT, sym, S.tail_scen("B4"), caps)
        res.append(metrics(eq.with_columns(pl.col("equity") / cap)))
    return dict(cand=name, capital=cap, slip=slip, **robust.summarise(res[0], res[1:]),
                _cal=[m["calmar"] for m in res[1:]], _dd=[m["dd"] for m in res[1:]])


def main():
    from lib import OUT
    F = fam()
    J = [(n, x, c, s) for n, x in F.items() for c, s in COND]
    with Pool(8) as pool:
        rows = list(pool.imap(job, J))
    base = {(r["capital"], r["slip"]): r for r in rows if r["cand"] == "B4"}
    out = []
    for r in rows:
        b = base[(r["capital"], r["slip"])]
        dc = np.array(r["_cal"]) / np.array(b["_cal"]) - 1
        ddd = (np.array(r["_dd"]) - np.array(b["_dd"])) * 100
        out.append({k: v for k, v in r.items() if not k.startswith("_")} |
                   dict(pair_cal_frac=float((dc > 0).mean()), pair_cal_med=float(np.median(dc)),
                        pair_dd_frac=float((ddd > 0).mean()), pair_dd_med=float(np.median(ddd)),
                        pt_dcagr=(r["cagr"] - b["cagr"]) * 100, pt_ddd=(r["dd"] - b["dd"]) * 100))
    df = pl.DataFrame(out)
    df.write_csv(OUT / "combos.csv")
    g = (df.group_by("cand", maintain_order=True)
         .agg(pl.col("nb_IS_calmar_med").mean().round(2).alias("score_IS"), pl.col("nb_calmar_med").mean().round(2).alias("nb_cal"),
              pl.col("nb_dd_p10").mean().round(4).alias("nb_dd_p10"), pl.col("nb_cagr_med").mean().round(3).alias("nb_cagr"),
              (pl.col("pair_cal_frac").mean()).round(2).alias("pair_cal_frac"), (pl.col("pair_cal_med").mean() * 100).round(1).alias("pair_cal%"),
              (pl.col("pair_dd_frac").mean()).round(2).alias("pair_dd_frac"), pl.col("pair_dd_med").mean().round(2).alias("pair_ddpp"),
              pl.col("pt_dcagr").median().round(1), pl.col("pt_ddd").median().round(2),
              ((pl.col("pt_dcagr") >= -5) & (pl.col("pt_ddd") >= -0.5)).sum().alias("n_pt_ok"))
         .sort("score_IS", descending=True))
    with pl.Config(tbl_rows=20, tbl_width_chars=230, tbl_cols=13):
        print(g)


if __name__ == "__main__":
    main()
