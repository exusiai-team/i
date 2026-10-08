"""U 口径重测 试错表"到期与平仓"一行的账户部分：U 默认的 MIN_0.25%（收盘前只买回短腿）对其他到期处理。

问题：expiry_rule.py 当年在 README 12 条件 + 补缺口 8 条件上比过到期模型（任其交割次日开盘清掉、README 旧规则整单平、
不同到期带宽）；U 换成 RUTW 0.1 张取整、补 2023-06-14 FOMC、6 个条件，默认档也换成了 C80G / B4G / B4XG。U 下 MIN_0.25% 还站得住吗？
方法：unified.run 的同一链条（R3.build → ER.adjust(model) → R3.portfolio），只换 adjust 的 model。
  model ∈ hold（不处理，内在价值结算，偏乐观的上界）、rule（README 旧规则：S ≤ 1.005·K_s 整单平）、deliver（任其交割、次日开盘清掉）、
  min_b（b ∈ 0 / 0.1% / 0.25% / 0.5% / 1%）、anchor_0.0025、minl_0.0025（长腿有 bid 时也卖）。
  动态到期带（expiry_dyn.py 的入选参数，决策现价 = 到期日 15:30 bar open，2023-11 前无日内数据的单保持持有）：
  dyn_F_0.0025（同一决策代理下的固定 0.25%，动态带的直接对照）、dyn_V1_0.75、dyn_V2_0.5、dyn_V2i_0.75、dyn_V4_0.5（V3 是事后盘口信号，不测）。
  多日流按状态动态平仓（dynexit.py，用 out/dynexit_models_xc.pkl 里 IS 选好的参数，不重选）：px_P1 / px_P1phi / px_P2 / px_P3f / px_P4 / px_P5，
  触发的单截断到该收盘，其余仍持有到期的单照 U 套 MIN_0.25%。
  档位 C80G / B4G / B4XG（现行）+ B4 / A5（当年对照）；6 个条件。
判定（与 expiry_rule 原规则一致）：hold 不可实盘，只作上界；其余模型对 MIN_0.25% 逐条件比"年化更高且回撤不深"；dyn_* 另对 dyn_F_0.0025 比。
输出 out/u2_expiry_models.csv。用法：python -B u2_expiry_models.py
"""
from __future__ import annotations

from multiprocessing import Pool

import polars as pl

import common as C
import dynexit as DX
import expiry_dyn as ED
import expiry_rule as ER
import r3_gapaware as R3
import transfer as TR
import unified as U

TIERS = ("C80G", "B4G", "B4XG", "B4", "A5")
MODELS = ("hold", "rule", "deliver", "min_0.0", "min_0.001", "min_0.0025", "min_0.005", "min_0.01", "anchor_0.0025", "minl_0.0025")
DYN = (("F", 0.0025), ("V1", 0.75), ("V2", 0.5), ("V2i", 0.75), ("V4", 0.5))
PX = ("P1", "P1phi", "P2", "P3f", "P4", "P5")


def _init():
    import pickle
    import warnings
    warnings.filterwarnings("ignore")
    d = pickle.loads((C.OUT / "dynexit_models_xc.pkl").read_bytes())
    fams = {f: d["chosen"][f][0] for f in PX}
    DX._acct_init(pickle.dumps(dict(M=d["M"], fams=fams)))


def variants(tr0, sym, slip):
    for m in MODELS:
        yield m, ER.adjust(tr0, sym, slip, m)
    for pol, par in DYN:
        yield f"dyn_{pol}_{par}", ED.adjust(tr0, sym, slip, pol, par)
    for f in PX:
        yield f"px_{f}", ER.adjust(DX.apply_policy(tr0, sym, slip, f, DX._W["fams"][f]), sym, slip, U.EXPIRY)


def job(args):
    tier, slip, cap = args
    lib = TR._lib()
    S = lib.S
    tr0, sym = R3.build(dict(S.TIERS[tier]), slip, lib.Gates(basis="patched"), True)
    rows = []
    for m, tr in variants(tr0, sym, slip):
        eq, _ = R3.portfolio(tr, lib.CAL, cap, U.spot(), sym, S.tail_scen(tier), S.TAIL_CAP.get(tier), U.LOT)
        eq = eq.with_columns(pl.col("equity") / cap)
        rows.append(dict(tier=tier, model=m, slip=slip, capital=cap, n_policy=sum(1 for x in tr if x.exit == "policy"),
                         **{k: float(v) for k, v in lib.metrics(eq).items()}))
    return rows


def main():
    jobs = [(t, s, c) for t in TIERS for s, c in U.CONDS]
    with Pool(3, initializer=_init) as p:
        df = pl.DataFrame([r for rs in p.map(job, jobs) for r in rs])
    df.write_csv(C.OUT / "u2_expiry_models.csv")
    base = df.filter(pl.col("model") == "min_0.0025").select("tier", "slip", "capital", pl.col("cagr").alias("cagr_b"), pl.col("dd").alias("dd_b"))
    j = df.join(base, on=["tier", "slip", "capital"])
    s = j.group_by("tier", "model").agg(
        dual=((pl.col("cagr") > pl.col("cagr_b")) & (pl.col("dd") >= pl.col("dd_b"))).sum(),
        d_cagr=((pl.col("cagr") - pl.col("cagr_b")) * 100).median().round(1),
        d_dd=((pl.col("dd") - pl.col("dd_b")) * 100).median().round(2),
        cagr25=pl.col("cagr").filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).first().round(3),
        dd25=pl.col("dd").filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).first().round(3),
    ).sort("tier", "model")
    pl.Config.set_tbl_rows(200)
    pl.Config.set_tbl_width_chars(200)
    print(s)
    b2 = df.filter(pl.col("model") == "dyn_F_0.0025").select("tier", "slip", "capital", pl.col("cagr").alias("cagr_b"), pl.col("dd").alias("dd_b"))
    j2 = df.filter(pl.col("model").str.starts_with("dyn_")).join(b2, on=["tier", "slip", "capital"])
    print("动态带对同一决策代理的固定 0.25%（dyn_F_0.0025）")
    print(j2.group_by("tier", "model").agg(
        dual=((pl.col("cagr") > pl.col("cagr_b")) & (pl.col("dd") >= pl.col("dd_b"))).sum(),
        d_cagr=((pl.col("cagr") - pl.col("cagr_b")) * 100).median().round(1),
        d_dd=((pl.col("dd") - pl.col("dd_b")) * 100).median().round(2)).sort("tier", "model"))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    main()
