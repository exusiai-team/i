"""真实表现体检里 README 还在用的两件事（其余的边际衰减、旧口径路径统计、Deflated Sharpe 在 2026-10-08 的代码清理里移除，
见 .agents/notes/implemented/testing/2026-10-05-real-performance-audit-tails-expiry-cost.md）。

boot   按周重抽：ISO 周为块有放回抽 5000 次（种子 0，各档共用同一组下标），全段长度与 52 周两个视野；
       报年化分位、回撤分位、52 周内回撤超过 20% / 30% / 40% 的概率、亏钱的概率（u_readme.py 用 U 的 $25k 曲线调用）。
tails  样本见过多少尾部（只用 ^RUT / ^VIX / ^VIX3M 真实日线，不碰期权损益）：周一→周二（周一 VIX ≤ 30）与
       周五→周一（周五 VIX ≤ 30 且 VIX/VIX3M < 1）跌 ≥ 3% 的次数，长期段 2006-07 → 2023-05 与样本段 2023-06 → 2026-09 各算一次，
       并按长期频率给出样本段"最多见到这么几次"的泊松概率。
用法（在 ab_xasset 下）：python -B realperf.py → out/realperf_tails.csv。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl
from scipy import stats

import common as C

NB, NY = 5000, 52


def mdd(p):
    return float((p / np.maximum.accumulate(p) - 1).min())


def boot(curves) -> pl.DataFrame:
    e = next(iter(curves.values()))
    wks = e["date"].dt.strftime("%G-%V").to_list()
    order = list(dict.fromkeys(wks))
    k = len(order)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    rng = np.random.default_rng(0)
    idx_full = rng.integers(0, k, (NB, k))
    idx_1y = rng.integers(0, k, (NB, NY))
    rows = []
    for (tier, fill), eq in curves.items():
        v = np.concatenate([[1.0], eq["equity"].to_numpy()])
        r = v[1:] / v[:-1] - 1
        blocks = {w: [] for w in order}
        for w, x in zip(wks, r):
            blocks[w].append(x)
        Bk = [np.array(blocks[w]) for w in order]
        for hz, I in (("full", idx_full), ("52w", idx_1y)):
            c, d = np.empty(NB), np.empty(NB)
            for j in range(NB):
                p = np.cumprod(1 + np.concatenate([Bk[i] for i in I[j]]))
                c[j] = p[-1] ** (1 / yrs) - 1 if hz == "full" else p[-1] - 1
                d[j] = min(mdd(np.concatenate([[1.0], p])), 0.0)
            rows.append(dict(tier=tier, basis="gapfill" if fill else "readme", horizon=hz, weeks=k,
                             ret_p5=np.percentile(c, 5), ret_p50=np.median(c), ret_p95=np.percentile(c, 95),
                             p_loss=(c < 0).mean(), dd_p50=np.median(d), dd_p5=np.percentile(d, 5), dd_p1=np.percentile(d, 1),
                             p_dd20=(d <= -0.20).mean(), p_dd30=(d <= -0.30).mean(), p_dd40=(d <= -0.40).mean()))
    return pl.DataFrame(rows)


# ---------- 5. 样本见过多少尾部 ----------
def tails() -> pl.DataFrame:
    px = {s: dict(zip(*C.yf_daily(s).sort("date").select("date", "close").to_dict(as_series=False).values()))
          for s in ("^RUT", "^VIX", "^VIX3M")}
    days = sorted(set(px["^RUT"]) & set(px["^VIX"]) & set(px["^VIX3M"]))
    periods = {"long": (date(2006, 7, 1), date(2023, 5, 31)), "sample": (date(2023, 6, 1), date(2026, 9, 30))}
    win = {"mon_tue": (0, 1, lambda d: px["^VIX"][d] <= 30),
           "fri_mon": (4, 0, lambda d: px["^VIX"][d] <= 30 and px["^VIX"][d] / px["^VIX3M"][d] < 1)}
    rows = []
    for w, (wd0, wd1, ok) in win.items():
        rate = None
        for p, (a, b) in periods.items():
            ev = [(d1, px["^RUT"][d1] / px["^RUT"][d0] - 1) for d0, d1 in zip(days, days[1:])
                  if a <= d0 <= b and d0.weekday() == wd0 and d1.weekday() == wd1 and ok(d0)]
            hits = [(d, r) for d, r in ev if r <= -0.03]
            yrs = (min(b, days[-1]) - a).days / 365.25
            row = dict(window=w, period=p, years=yrs, n=len(ev), n_drop3=len(hits), freq=len(hits) / len(ev),
                       per_year=len(hits) / yrs, worst=min(r for _, r in ev),
                       events=";".join(f"{d}:{r:.2%}" for d, r in hits) if p == "sample" else "")
            if p == "long":
                rate = row["freq"]
            else:
                row["expected"] = rate * len(ev)
                row["p_at_most_observed"] = float(stats.poisson.cdf(len(hits), rate * len(ev)))
            rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(4)
    tl = tails()
    tl.write_csv(C.OUT / "realperf_tails.csv")
    print(tl)


if __name__ == "__main__":
    main()
