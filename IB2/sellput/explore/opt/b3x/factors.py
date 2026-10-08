"""B3 之后的候选因素诊断：逐笔"每单位风险收益"（与定仓无关）按因素分三档，IS 与 REP 分开看。

因素只用开仓日收盘及以前可知的数据（yfinance 日线，不复权收盘）：
  iwm_r5      IWM 5 日涨跌
  iwm_ma20    IWM 收盘 / 20 日均线 − 1
  iwm_ma50    IWM 收盘 / 50 日均线 − 1
  vix         VIX 收盘
  vix_d5      VIX 5 日变化（点）
  ts          VIX / VIX3M
  rv10_vix    IWM 10 日已实现波动（年化）/ VIX
  opex_wk     是否月度到期周（当月第三个周五所在周）
  me5         距月末 ≤ 5 个交易日
分档用 IS 段的三分位点（REP 用同一切点）。报告每档 n、均值、亏损概率、最差，和 IS 的高档 − 低档 t 值。
写 b3x/out/factors.csv。只读缓存、禁网。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402

IS_END = date(2025, 9, 24)


def features(off) -> pl.DataFrame:
    def d(t):
        return off.yf_daily(t).select("date", pl.col("close").alias(t.replace("^", "")))
    f = d("IWM").join(d("^VIX"), on="date").join(d("^VIX3M"), on="date", how="left").sort("date")
    r = pl.col("IWM").log().diff()
    f = f.with_columns(
        (pl.col("IWM") / pl.col("IWM").shift(5) - 1).alias("iwm_r5"),
        (pl.col("IWM") / pl.col("IWM").rolling_mean(20) - 1).alias("iwm_ma20"),
        (pl.col("IWM") / pl.col("IWM").rolling_mean(50) - 1).alias("iwm_ma50"),
        pl.col("VIX").alias("vix"),
        (pl.col("VIX") - pl.col("VIX").shift(5)).alias("vix_d5"),
        (pl.col("VIX") / pl.col("VIX3M")).alias("ts"),
        (r.rolling_std(10) * np.sqrt(252) * 100 / pl.col("VIX")).alias("rv10_vix"),
    )
    days = f["date"].to_list()
    third_fri = {}
    for x in days:
        k = (x.year, x.month)
        if k not in third_fri:
            fr = [y for y in (date(x.year, x.month, dd) for dd in range(1, 29)) if y.weekday() == 4]
            third_fri[k] = fr[2]
    opex = [int(abs((x - third_fri[(x.year, x.month)]).days) <= 4 and x.isocalendar()[1] == third_fri[(x.year, x.month)].isocalendar()[1])
            for x in days]
    me = []
    for i, x in enumerate(days):
        j = i
        while j + 1 < len(days) and days[j + 1].month == x.month:
            j += 1
        me.append(int(j - i < 5))
    return f.with_columns(pl.Series("opex_wk", opex), pl.Series("me5", me))


FACTORS = ("iwm_r5", "iwm_ma20", "iwm_ma50", "vix", "vix_d5", "ts", "rv10_vix", "opex_wk", "me5")


def main():
    OUT.mkdir(exist_ok=True)
    off = gl.Offline()
    import strategy as S
    off.tier = S.TIERS["B3"]
    tr = off.flatten(off.load_streams(0.5))
    f = features(off)
    rows = [dict(date=x.t0, stream=x.info["stream"], ret=float(np.sum(x.pnl)) / x.risk) for x in tr]
    d = pl.DataFrame(rows).join(f, on="date", how="left").with_columns((pl.col("date") <= IS_END).alias("IS"))
    out = []
    for fac in FACTORS:
        z = d.drop_nulls(fac)
        if fac in ("opex_wk", "me5"):
            z = z.with_columns(pl.col(fac).cast(pl.Int32).alias("b"))
        else:
            q1, q2 = z.filter(pl.col("IS"))[fac].quantile(1 / 3), z.filter(pl.col("IS"))[fac].quantile(2 / 3)
            z = z.with_columns(pl.when(pl.col(fac) <= q1).then(0).when(pl.col(fac) <= q2).then(1).otherwise(2).alias("b"))
        for seg in (True, False):
            s = z.filter(pl.col("IS") == seg)
            for b in sorted(s["b"].unique().to_list()):
                v = s.filter(pl.col("b") == b)["ret"].to_numpy()
                out.append(dict(factor=fac, seg="IS" if seg else "REP", bucket=b, n=len(v), mean=float(v.mean()),
                                p_loss=float((v < 0).mean()), worst=float(v.min())))
            lo = s.filter(pl.col("b") == s["b"].min())["ret"].to_numpy()
            hi = s.filter(pl.col("b") == s["b"].max())["ret"].to_numpy()
            t = (hi.mean() - lo.mean()) / np.sqrt(hi.var(ddof=1) / len(hi) + lo.var(ddof=1) / len(lo))
            out.append(dict(factor=fac, seg=("IS" if seg else "REP"), bucket=-1, n=len(hi) + len(lo),
                            mean=float(hi.mean() - lo.mean()), p_loss=float("nan"), worst=float(t)))
    o = pl.DataFrame(out)
    o.write_csv(OUT / "factors.csv")
    pl.Config.set_tbl_rows(200)
    pl.Config.set_tbl_width_chars(200)
    piv = (o.filter(pl.col("bucket") >= 0).with_columns((pl.col("mean") * 100).round(2))
           .pivot(on=["seg", "bucket"], index="factor", values="mean"))
    print("mean ret per unit risk (%), buckets 0/1/2 (low→high):")
    print(piv)
    print(o.filter(pl.col("bucket") == -1).select("factor", "seg", (pl.col("mean") * 100).round(2).alias("hi_minus_lo_pct"),
                                                 pl.col("worst").round(2).alias("t")))


if __name__ == "__main__":
    main()
