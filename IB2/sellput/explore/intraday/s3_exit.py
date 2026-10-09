"""S3 平仓择时：15:50 开仓的 IWM 价差，逐分钟套 rules.py 的平仓规则，和持有到期（到期日 15:50 按 IBKR 规则）比。

切分沿用 PR #15（事先定，不看保留段）：选参段 SEL = 2021-10-18 → 2025-09-24（IWM 周一到期挂牌起），保留段 HOLD = 2025-09-25 → 2026-09-23；
SEL 内 3 折向前滚动（测试段 F1 2022-10 → 2023-09、F2 2023-10 → 2024-09、F3 2024-10 → 2025-09-24）。
1. 流层面（out/s3_stream.csv）：16 个 (Δ, 宽) × 4 个开仓位 × 全部规则，每笔按 1 美元风险，SEL / HOLD / 各折的
   年化、回撤、年化 / |回撤|、最差一笔、平均每笔收益。门槛与 U 相同（只在 EOD 版会开的日子开）。
2. 规则族的选择（out/s3_pick.csv）：每折只用训练段（2021-10-18 → 该折测试段前一天），按"现行与新档用到的 IWM 流"平均的
   年化 / |回撤| 相对 hold 的提升挑每个族里最好的参数，看它在该折测试段是否仍优于 hold。
用法：THETADATA_TIER=value python -B s3_exit.py
"""
from __future__ import annotations

import multiprocessing as mp
from datetime import date, timedelta

import numpy as np
import polars as pl

import isim as I
import rules as R

S0, SEL_END = date(2021, 10, 18), date(2025, 9, 24)
HOLD = (date(2025, 9, 25), date(2026, 9, 23))
FOLDS = {"F1": (date(2022, 10, 1), date(2023, 9, 30)), "F2": (date(2023, 10, 1), date(2024, 9, 30)),
         "F3": (date(2024, 10, 1), SEL_END)}
SEGS = {"SEL": (S0, SEL_END), "HOLD": HOLD, **FOLDS, **{f"{k}tr": (S0, a - timedelta(days=1)) for k, (a, _) in FOLDS.items()}}
SLOT_NAME = {(4, 1): "f1", (0, 1): "m1", (0, 2): "m2", (4, 2): "f2"}
TIER_KEYS = {(4, 1, 0.20, 0.08), (4, 1, 0.20, 0.04), (0, 1, 0.20, 0.08), (0, 1, 0.20, 0.04), (0, 2, 0.20, 0.02),
             (4, 2, 0.20, 0.04), (4, 1, 0.25, 0.12), (0, 1, 0.25, 0.12), (0, 2, 0.10, 0.12), (4, 2, 0.10, 0.12)}


def gated_days():
    """U 的门槛：每个 (星期几, h, Δ, 宽) 在 EOD 版会开仓的日子（lib._trades 已按 VIX / 期限结构 / FOMC 过滤）。"""
    lib = I.TR._lib()
    g = lib.Gates(basis="patched")
    out = {}
    for (wd, H, d, w) in {k[:4] for k in I.paths("grid")[0]}:
        out[(wd, H, d, w)] = {x.t0 for x in lib._trades("IWM", wd, H, d, w, None, 0.5, g)}
    return out


def seg_metrics(trades, cal, a, z):
    from strat import daily_pnl, metrics
    tr = [x for x in trades if a <= x.t0 <= z]
    if len(tr) < 10:
        return {}
    c = [d for d in cal if a <= d <= z]
    pnl, risk = daily_pnl(tr, c)
    m = metrics(pnl, risk, c)
    r = np.array([x.total / x.risk for x in tr])
    return dict(n=len(tr), ann=m.get("ann", np.nan), mdd=m.get("mdd", np.nan), ratio=m.get("ratio", np.nan),
                mean=float(r.mean()), worst=float(r.min()), win=float((r > 0).mean()),
                early=float(np.mean([x.exit == "i_rule" for x in tr])))


def job(a):
    key, rule_names, slip = a
    idx, fwd = I.paths("grid")
    ps = idx[(*key, I.DECIDE)]
    days = GATED[key]
    cal = I.L.cal_long()
    rows = []
    for rn in rule_names:
        rule = R.make(rn)
        tr = [y for t0, p in sorted(ps.items()) if t0 in days
              for y in [I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip, rule)] if y is not None]
        for s, (a_, z) in SEGS.items():
            m = seg_metrics(tr, cal, a_, z)
            if m:
                rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], slot=SLOT_NAME[key[:2]], rule=rn,
                                 family=rn.split("_")[0], slip=slip, seg=s, tier_stream=key in TIER_KEYS, **m))
    return rows


GATED: dict = {}


def _init():
    global GATED
    GATED = gated_days()


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    keys = sorted({k[:4] for k in I.paths("grid")[0]})
    jobs = [(k, R.ALL, s) for k in keys for s in (0.5, 1.0)]
    with mp.get_context("spawn").Pool(4, initializer=_init) as pool:
        rows = [r for x in pool.imap_unordered(job, jobs) for r in x]
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s3_stream.csv")
    base = df.filter(pl.col("rule") == "hold").select("wd", "H", "delta", "width", "slip", "seg",
                                                     b_ratio="ratio", b_ann="ann", b_mdd="mdd", b_mean="mean", b_worst="worst")
    d = df.join(base, on=["wd", "H", "delta", "width", "slip", "seg"]).with_columns(
        d_ratio=pl.col("ratio") - pl.col("b_ratio"), d_ann=pl.col("ann") - pl.col("b_ann"), d_mdd=pl.col("mdd") - pl.col("b_mdd"),
        d_mean=pl.col("mean") - pl.col("b_mean"))
    # 每折：训练段里每个族选"现行 + 新档 IWM 流"平均 d_ratio 最高的参数 → 测试段
    picks = []
    for f in FOLDS:
        tr = d.filter(pl.col("tier_stream") & (pl.col("seg") == f"{f}tr") & (pl.col("slip") == 0.5))
        te = d.filter(pl.col("tier_stream") & (pl.col("seg") == f) & (pl.col("slip") == 0.5))
        for fam in R.FAMILIES:
            if fam == "hold":
                continue
            g = tr.filter(pl.col("family") == fam).group_by("rule").agg(pl.col("d_ratio").mean(), pl.col("d_mean").mean(),
                                                                       pl.col("d_mdd").mean()).sort("d_ratio", descending=True)
            best = g.row(0, named=True)
            t = te.filter(pl.col("rule") == best["rule"]).select(pl.col("d_ratio").mean(), pl.col("d_mean").mean(),
                                                                 pl.col("d_mdd").mean(), (pl.col("d_ratio") > 0).mean().alias("frac_up"))
            picks.append(dict(fold=f, family=fam, rule=best["rule"], tr_d_ratio=best["d_ratio"], tr_d_mean=best["d_mean"],
                              tr_d_mdd=best["d_mdd"], te_d_ratio=t["d_ratio"][0], te_d_mean=t["d_mean"][0], te_d_mdd=t["d_mdd"][0],
                              te_frac_up=t["frac_up"][0]))
    pk = pl.DataFrame(picks)
    pk.write_csv(I.OUT / "s3_pick.csv")
    print(pk.with_columns(pl.col(pl.Float64).round(4)).sort("family", "fold"))
    summ = (d.filter(pl.col("tier_stream") & pl.col("seg").is_in(["SEL", "HOLD"]))
            .group_by("seg", "slip", "family", "rule").agg(pl.col("d_ratio").mean(), pl.col("d_ann").mean(), pl.col("d_mdd").mean(),
                                                         pl.col("d_mean").mean(), pl.col("early").mean(), (pl.col("d_ratio") > 0).mean().alias("frac_up"))
            .sort("seg", "slip", "d_ratio", descending=[False, False, True]))
    summ.write_csv(I.OUT / "s3_summary.csv")
    print(summ.filter(pl.col("slip") == 0.5).with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    main()
