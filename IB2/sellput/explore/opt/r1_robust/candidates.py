"""R1-2：候选配置的点表现 + 邻域表现（robust.py），条件 $25k / $1M × slip 0.5。

候选先写死在 CANDS 里再看结果（预注册）：都是 B4 的小改动，来自 audit_A / audit_E 里点上不差的方向，
外加"行权价阶梯"（核心 IWM 流的权重平分到 Δ 0.15 / 0.20 / 0.25 三档，总权重不变）。
选法：邻域 IS Calmar 中位（两种资金平均）最高；同时报全段与 REP。不改 strategy.py。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B candidates.py
"""
from __future__ import annotations

from multiprocessing import Pool

import polars as pl

COND = [(25_000, 0.5), (1_000_000, 0.5)]


def _mod(defs, w, name, **kw):
    return {**defs, name: {**defs[name], **kw}}, w


def _drop(defs, w, name):
    return defs, {k: v for k, v in w.items() if k != name}


def _ladder(defs, w, name, deltas=(0.15, 0.20, 0.25)):
    d2, w2 = dict(defs), {}
    for k, v in w.items():
        if k != name:
            w2[k] = v
            continue
        for dl in deltas:
            n = f"{name}@{dl}"
            d2[n] = {**defs[name], "delta": dl}
            w2[n] = v / len(deltas)
    return d2, w2


def _scale(defs, w, k):
    return defs, {n: v * k for n, v in w.items()}


def cands():
    from lib import tier_defs
    d, w = tier_defs("B4")
    C = {"B4": (d, w)}
    C["thu6_tp0.2"] = _mod(d, w, "spy_thu6", tp=0.2)
    C["thu6_d0.20"] = _mod(d, w, "spy_thu6", delta=0.20)
    C["thu6_w0.04"] = _mod(d, w, "spy_thu6", width=0.04)
    C["fri2_w0.02"] = _mod(d, w, "iwm_fri2", width=0.02)
    C["drop_spy_fri1_w"] = _drop(d, w, "spy_fri1_w")
    C["drop_spy_thu6"] = _drop(d, w, "spy_thu6")
    C["drop_iwm_fri1"] = _drop(d, w, "iwm_fri1")
    C["ladder_fri1_w4"] = _ladder(d, w, "iwm_fri1_w4")
    C["ladder_mon1_w4"] = _ladder(d, w, "iwm_mon1_w4")
    x = _ladder(*_ladder(d, w, "iwm_fri1_w4"), "iwm_mon1_w4")
    C["ladder_both"] = x
    C["ladder_both_mon2"] = _ladder(*x, "iwm_mon2")
    y = _mod(*_mod(d, w, "spy_thu6", tp=0.2), "iwm_fri2", width=0.02)
    C["tp0.2+fri2w2"] = y
    C["tp0.2+fri2w2+drop_fri1w"] = _drop(*y, "spy_fri1_w")
    C["tp0.2+fri2w2+ladder_both"] = _ladder(*_ladder(*y, "iwm_fri1_w4"), "iwm_mon1_w4")
    for k in (0.9, 1.1):
        C[f"B4x{k}"] = _scale(d, w, k)
        C[f"ladder_both_x{k}"] = _scale(*x, k)
    return C


def job(args):
    from robust import neighbourhood, summarise
    name, (defs, w) = args
    out = []
    for cap, slip in COND:
        p, nb = neighbourhood(defs, w, slip, cap)
        out.append(dict(cand=name, capital=cap, slip=slip, **summarise(p, nb)))
    return out


def main():
    from lib import OUT
    C = cands()
    with Pool(8) as pool:
        rows = [r for rs in pool.imap(job, list(C.items())) for r in rs]
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "candidates.csv")
    g = (df.group_by("cand", maintain_order=True)
         .agg(pl.col("nb_IS_calmar_med").mean().round(2).alias("score_IS"),
              pl.col("nb_calmar_med").mean().round(2).alias("nb_cal"), pl.col("nb_calmar_p10").mean().round(2).alias("nb_cal_p10"),
              pl.col("nb_dd_med").mean().round(4).alias("nb_dd"), pl.col("nb_dd_p10").mean().round(4).alias("nb_dd_p10"),
              pl.col("nb_cagr_med").mean().round(3).alias("nb_cagr"), pl.col("nb_REP_med").mean().round(2).alias("nb_REP"),
              pl.col("cagr").first().round(3).alias("cagr25"), pl.col("dd").first().round(4).alias("dd25"),
              pl.col("cagr").last().round(3).alias("cagr1m"), pl.col("dd").last().round(4).alias("dd1m"))
         .sort("score_IS", descending=True))
    with pl.Config(tbl_rows=40, tbl_width_chars=220, tbl_cols=14):
        print(g)


if __name__ == "__main__":
    main()
