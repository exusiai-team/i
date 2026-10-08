"""G22：逐笔"这一笔有多贵"能不能事前预测收益——IWM 周五 / 周一 1 天流（0.20Δ / 宽 8%，现行门槛）。

事前特征（开仓日收盘可知）：
  vrp20   = 短腿 IV² × 日历年化时间 ÷ (IWM 20 日实现方差 × 1/252)       期权定价的方差 / 近期每日实现方差
  vrp5    = 同上，5 日实现
  vrpwk   = 同上，分母换成过去 12 个同类区间（周末 / 周一→周二）的实现方差
  cr_rv   = 权利金 / 宽度 ÷ (IWM 20 日实现日波动)                      每单位真实波动收多少
  z_rv    = ln(F / 短腿行权价) ÷ IWM 20 日实现日波动                   短腿离现价几个"真实"σ
每个特征与 ror 的 Spearman 秩相关，分 P0 / DEV / REP；另报 IS 三分位的 mean ror。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from data import yf_daily
from final import _sig
from g_lib import panel, vix_ok

P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)
seg = lambda t: "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")

px = yf_daily("IWM").select("date", "close").sort("date")
lr = np.log(px["close"].to_numpy())
dates = px["date"].to_list()
ret = np.diff(lr, prepend=np.nan)
IDX = {d: i for i, d in enumerate(dates)}


def rv(i, n):
    x = ret[max(1, i - n + 1): i + 1]
    return np.sqrt(np.mean(x ** 2)) if len(x) else np.nan


def interval_rv(i, wd, n=12):
    """过去 n 个同类区间（周五收盘 → 下个交易日收盘，或周一 → 周二）的实现方差（每区间）。"""
    out = []
    j = i - 1
    while j > 0 and len(out) < n:
        if dates[j].weekday() == wd and j + 1 < len(dates) and j + 1 <= i:
            out.append(ret[j + 1] ** 2)
        j -= 1
    return np.mean(out) if out else np.nan


def feats(sym="IWM", wd=4, dl=0.20, w=0.08):
    rows = []
    for t0, p in panel(sym)[(wd, 1, dl, w)].items():
        if not vix_ok(t0) or (wd == 4 and _sig()[t0]["ts"] >= 1.0) or t0 not in IDX:
            continue
        c0 = p["m"][0] + 0.5 * p["h"][0]
        if c0 >= 0 or not np.isfinite(p["iv"][0]):
            continue
        W = (p["Ks"] - p["Kl"]) * 100
        i = IDX[t0]
        T = (p["E"] - t0).days / 365
        imp = p["iv"][0] ** 2 * T
        r20, r5 = rv(i, 20), rv(i, 5)
        rows.append(dict(t0=t0, seg=seg(t0), ror=(p["final"] - c0 - p["fee"]) / (W + c0),
                         vrp20=imp / r20 ** 2, vrp5=imp / r5 ** 2, vrpwk=imp / interval_rv(i, wd),
                         cr_rv=(-c0 / W) / r20, z_rv=np.log(p["F"][0] / p["Ks"]) / r20))
    return pl.DataFrame(rows)


if __name__ == "__main__":
    pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(3); pl.Config.set_tbl_rows(40)
    F = ["vrp20", "vrp5", "vrpwk", "cr_rv", "z_rv"]
    for wd, lab in ((4, "周五→周一"), (0, "周一→周二")):
        out = []
        for dl in (0.15, 0.20, 0.25, 0.30):
            for w in (0.02, 0.04, 0.08):
                d = feats("IWM", wd, dl, w)
                for f in F:
                    row = dict(delta=dl, width=w, feat=f)
                    for s in ("P0", "DEV", "REP"):
                        x = d.filter(pl.col("seg") == s)
                        row[s] = x.select(pl.corr(f, "ror", method="spearman")).item() if x.height > 8 else np.nan
                    out.append(row)
        o = pl.DataFrame(out)
        print(f"\n== {lab}：特征与逐笔 ror 的 Spearman 秩相关（12 个 Δ × 宽度 格子的中位数；同号格子比例）")
        print(o.group_by("feat").agg(*[pl.col(s).median().alias(s) for s in ("P0", "DEV", "REP")],
                                     ((pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("REP") > 0)).mean().alias("三段都正"),
                                     ((pl.col("P0") < 0) & (pl.col("DEV") < 0) & (pl.col("REP") < 0)).mean().alias("三段都负")).sort("feat"))
        d = feats("IWM", wd)
        isd = d.filter(pl.col("seg") != "REP")
        print(f"   0.20Δ / 宽 8%，IS 三分位（按 IS 切点）的 mean ror，REP 同切点：")
        for f in F:
            q = isd[f].quantile(1 / 3), isd[f].quantile(2 / 3)
            b = lambda x: x.with_columns(pl.when(pl.col(f) < q[0]).then(pl.lit("低")).when(pl.col(f) < q[1]).then(pl.lit("中")).otherwise(pl.lit("高")).alias("b"))
            a1 = b(isd).group_by("b").agg(pl.col("ror").mean()).sort("b")
            a2 = b(d.filter(pl.col("seg") == "REP")).group_by("b").agg(pl.col("ror").mean(), pl.len()).sort("b")
            print(f"   {f:6s} IS {dict(zip(a1['b'], [round(x, 4) for x in a1['ror']]))}  REP {dict(zip(a2['b'], [round(x, 4) for x in a2['ror']]))}")
