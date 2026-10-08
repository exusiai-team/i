"""G06：开仓门槛——什么状态下周末 / 周一→周二的跌幅风险被低估。

(1) 长历史真实统计（^RUT 1990 起；VIX 期限结构 2006-07 起）：普通周末（周五 → 下周一，跨 3 个日历天）与周一 → 周二，
    按开仓当天收盘可知的状态分桶，报 P(跌 ≥ 2%)、P(跌 ≥ 3%)、以 VIX 隐含 1 日 σ 为单位的跌幅 P(z ≤ −2)。只在 VIX ≤ 30 时统计。
(2) 真实期权（2023-06 起，g01 面板）：iwm_fri1 / iwm_mon1 附近的结构（Δ 0.15–0.30 × 宽 2%–8%），同样分桶的 mean ror。
两者分开报告，不合成净值。门槛要同时满足：(1) 里尾部显著变重，(2) 里这一桶的权利金没有补偿。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from data import yf_daily
from g_lib import panel

CUT = date(2025, 9, 24)


def closes(t, name):
    return yf_daily(t).select("date", pl.col("close").alias(name))


d = (closes("^RUT", "rut").join(closes("^VIX", "vix"), on="date", how="left").join(closes("^VIX3M", "vix3m"), on="date", how="left")
     .join(closes("^VIX9D", "vix9d"), on="date", how="left").join(closes("^VVIX", "vvix"), on="date", how="left").sort("date"))
lr = pl.col("rut").log().diff()
d = d.with_columns(
    (pl.col("vix") / pl.col("vix3m")).alias("ts"), (pl.col("vix9d") / pl.col("vix")).alias("ts9"),
    (pl.col("vix") / pl.col("vix").shift(1) - 1).alias("dvix1"), (pl.col("vix") / pl.col("vix").shift(5) - 1).alias("dvix5"),
    (pl.col("rut") / pl.col("rut").shift(1) - 1).alias("r1"), (pl.col("rut") / pl.col("rut").shift(5) - 1).alias("r5"),
    (pl.col("rut") / pl.col("rut").rolling_mean(20) - 1).alias("ma20"), (pl.col("rut") / pl.col("rut").rolling_mean(50) - 1).alias("ma50"),
    (pl.col("rut") / pl.col("rut").rolling_mean(200) - 1).alias("ma200"),
    (lr.rolling_std(20) * np.sqrt(252) * 100).alias("rv20"), (lr.rolling_std(5) * np.sqrt(252) * 100).alias("rv5"),
    (pl.col("rut").shift(-1) / pl.col("rut") - 1).alias("fwd"), pl.col("date").shift(-1).alias("nxt"),
).with_columns((pl.col("vix") - pl.col("rv20")).alias("vrp"), (pl.col("rv5") / pl.col("rv20")).alias("rvr"),
               (pl.col("fwd") / (pl.col("vix") / 100 / np.sqrt(252))).alias("z"))
d = d.with_columns(((pl.col("nxt") - pl.col("date")).dt.total_days()).alias("gap"), pl.col("date").dt.weekday().alias("wd"))
# polars weekday: 1 = 周一 … 5 = 周五
wk = d.filter((pl.col("wd") == 5) & (pl.col("gap") == 3) & (pl.col("vix") <= 30)).with_columns(pl.lit("周末").alias("leg"))
mo = d.filter((pl.col("wd") == 1) & (pl.col("gap") == 1) & (pl.col("vix") <= 30)).with_columns(pl.lit("周一→周二").alias("leg"))
ev = pl.concat([wk, mo])

BUCKETS = {
    "vix": [15, 20, 25], "ts": [0.85, 0.92, 1.0], "ts9": [0.9, 1.0], "dvix1": [-0.05, 0.05, 0.10], "dvix5": [-0.10, 0.10, 0.25],
    "r1": [-0.01, 0.0, 0.01], "r5": [-0.03, 0.0, 0.03], "ma20": [-0.02, 0.0, 0.02], "ma200": [-0.05, 0.0, 0.05],
    "vrp": [0, 4, 8], "rvr": [0.8, 1.2, 1.6], "vvix": [90, 105, 120],
}


def bucketize(df, f):
    cuts = BUCKETS[f]
    labels = [f"<{cuts[0]}"] + [f"{a}~{b}" for a, b in zip(cuts, cuts[1:])] + [f"≥{cuts[-1]}"]
    return df.filter(pl.col(f).is_not_null() & pl.col(f).is_not_nan()).with_columns(
        pl.col(f).cut(cuts, labels=labels, left_closed=True).alias("b"))


def long_hist(f):
    x = bucketize(ev, f)
    return (x.group_by("leg", "b").agg(pl.len().alias("n"), (pl.col("fwd") <= -0.02).mean().alias("P≤−2%"),
                                       (pl.col("fwd") <= -0.03).mean().alias("P≤−3%"), (pl.col("z") <= -2).mean().alias("P(z≤−2)"),
                                       pl.col("fwd").min().alias("最差"))
            .sort("leg", "b"))


# 期权样本：iwm_fri1 / iwm_mon1 邻近结构，逐笔 ror（slip 0.5，持有到期），附上开仓状态
S = {r["date"]: r for r in d.iter_rows(named=True)}
rows = []
for wd, leg in ((4, "周末"), (0, "周一→周二")):
    for dl in (0.15, 0.20, 0.25, 0.30):
        for w in (0.02, 0.04, 0.08):
            for t0, p in panel("IWM").get((wd, 1, dl, w), {}).items():
                s = S.get(t0)
                if s is None or s["vix"] is None or s["vix"] > 30:
                    continue
                cost0 = p["m"][0] + 0.5 * p["h"][0]
                if cost0 >= 0:
                    continue
                risk = (p["Ks"] - p["Kl"]) * 100 + cost0
                ror = (p["final"] - cost0 - p["fee"]) / risk
                rows.append({"leg": leg, "delta": dl, "width": w, "t0": t0, "seg": "IS" if t0 <= CUT else "REP", "ror": ror,
                             **{f: s[f] for f in BUCKETS}})
opt = pl.DataFrame(rows)


def opt_tab(f):
    x = bucketize(opt, f)
    # 先按 (结构, 桶) 求均值，再在 12 个结构间取中位数：每个结构等权
    g = x.group_by("leg", "seg", "b", "delta", "width").agg(pl.col("ror").mean().alias("m"), pl.len().alias("n"),
                                                            (pl.col("ror") < 0).mean().alias("lose"))
    return (g.group_by("leg", "seg", "b").agg(pl.col("m").median().alias("mean_ror"), pl.col("n").median().alias("笔数"),
                                              pl.col("lose").median().alias("亏损占比"))
            .pivot(on="seg", index=["leg", "b"], values=["mean_ror", "笔数", "亏损占比"]).sort("leg", "b"))


if __name__ == "__main__":
    base = ev.group_by("leg").agg(pl.len(), (pl.col("fwd") <= -0.02).mean().alias("P≤−2%"), (pl.col("fwd") <= -0.03).mean().alias("P≤−3%"),
                                  (pl.col("z") <= -2).mean().alias("P(z≤−2)"))
    with pl.Config(tbl_rows=60, tbl_width_chars=220, float_precision=4):
        print("== 基准（VIX ≤ 30）", ev["date"].min(), "→", ev["date"].max())
        print(base)
        for f in BUCKETS:
            print(f"\n######## {f}")
            print(long_hist(f))
            print(opt_tab(f))
