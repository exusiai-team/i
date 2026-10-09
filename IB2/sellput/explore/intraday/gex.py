"""持仓量訊號：每天开盘前已知的做市商 gamma 敞口（GEX）与 put / call 持仓比，给 s10_gex.py 做开仓过滤。

数据：ThetaData Value 的每日持仓量（data/extra/theta/raw/<SYM>/<SYM>_oi_dte50_*.parquet，06:30 发布，反映前一交易日收盘），
     前一交易日 EOD 链的隐含波动率与平价远期（opt/_enriched_value/<SYM>_dte50.parquet）。所以 t 日的特征在 t 日开盘前就知道。
口径（SqueezeMetrics 惯例）：做市商持有客户卖出的 call（+γ）、客户买入的 put（−γ）。
  GEX(S) = Σ 符号 × OI × Γ(S) × 100 × S² × 1%（每 1% 涨跌做市商要对冲的美元），Γ 用 Black-76、各合约前一日的隐含波动率。
特征（date = 决策日 t）：
  gex_n    = GEX(F) / Σ OI × Γ(F) × 100 × F² × 1%（净 gamma 占总 gamma 的比例，−1 … 1，不随市值变）
  gex_n7   = 同上，只算 7 个日历日内到期的
  flip     = ln(F / 零 gamma 价位)；F 上下 10% 内找不到零点时取 ±0.10（> 0 = 现价在翻转点之上，正 gamma 区）
  pcr / pcr7 = put OI / call OI（全部 / 7 天内）
  F        = 前一交易日收盘的平价远期（最近到期）
用法：THETADATA_TIER=value python -B gex.py SPY IWM   → out/gex_<SYM>.parquet
"""
from __future__ import annotations

import sys
from datetime import date

import numpy as np
import polars as pl

import iq

OUT = iq.HERE / "out"
GRID = np.linspace(0.90, 1.10, 81)


def chains(sym: str) -> pl.DataFrame:
    return (pl.scan_parquet(iq.data.ENRICHED / f"{sym}_dte50.parquet")
            .filter(pl.col("iv").is_finite() & (pl.col("iv") > 0.01) & (pl.col("iv") < 3) & (pl.col("T") > 0))
            .select("date", "expiration", "strike", "right", "iv", "F", "T").collect())


def oi(sym: str) -> pl.DataFrame:
    # 惰性读、过滤后再按 load_cached 的立即读取顺序排（各日的合约顺序决定 day_feats 求和的顺序）
    q = iq.load_cached("option-oi", sym, {"max_dte": 50}, date(2020, 1, 1), None, cache=iq.data.THETA_EXTRA, lazy=True)
    return (q.filter(pl.col("open_interest") > 0).sort("date", "expiration", "right", "strike")
            .select("date", "expiration", "strike", "right", pl.col("open_interest").alias("oi")).collect())


def gamma(F, K, sig, T, s=None, h=None):
    """s = σ√T、h = 0.5·s·s 不随 F 变，同一天反复算时由调用方先算好传进来（逐位相同）。"""
    s = sig * np.sqrt(T) if s is None else s
    h = 0.5 * s * s if h is None else h
    d1 = (np.log(F / K) + h) / s
    # = norm.pdf(d1)（scipy 1.18 的 _norm_pdf，loc 0 / scale 1 时逐位相同，±inf → 0、nan → nan 也一样），
    # 省掉每次调用的参数检查：一天 83 次、1,700 天，norm.pdf 的开销原来占 build 的六成
    return np.exp(-d1**2 / 2.0) / _NORM_C / (F * s)


_NORM_C = np.sqrt(2 * np.pi)


def day_feats(g: pl.DataFrame) -> dict:
    K, sig, T = g["strike"].to_numpy(), g["iv"].to_numpy(), g["T"].to_numpy()
    sgn = np.where(g["right"].to_numpy() == "C", 1.0, -1.0)
    n = g["oi"].to_numpy().astype(float)
    near = (g["dte"].to_numpy() <= 7)
    F0 = float(g["F0"][0])

    s0 = sig * np.sqrt(T)
    h0 = 0.5 * s0 * s0

    def dollar_gamma(S):
        return gamma(S, K, sig, T, s0, h0) * n * 100 * S * S * 0.01
    # 81 个价位逐个算一维数组：试过一次算 (81, 合约数) 矩阵，逐位相同但 SPY 反而 9.6 s → 16.3 s（临时数组出了缓存，pyinstrument）
    G0 = dollar_gamma(F0)
    net, tot = float((sgn * G0).sum()), float(G0.sum())
    net7, tot7 = float((sgn[near] * G0[near]).sum()), float(G0[near].sum())
    curve = np.array([float((sgn * dollar_gamma(F0 * x)).sum()) for x in GRID])
    flip = np.nan
    sgn_c = np.sign(curve)
    cross = np.where(sgn_c[:-1] * sgn_c[1:] < 0)[0]
    if len(cross):
        j = cross[np.argmin(np.abs(GRID[cross] - 1))]
        x0, x1, y0, y1 = GRID[j], GRID[j + 1], curve[j], curve[j + 1]
        flip = -np.log(x0 + (x1 - x0) * (-y0) / (y1 - y0))
    else:
        flip = 0.10 * np.sign(net)
    put, call = n[sgn < 0].sum(), n[sgn > 0].sum()
    put7, call7 = n[(sgn < 0) & near].sum(), n[(sgn > 0) & near].sum()
    return dict(gex_n=net / tot if tot else np.nan, gex_n7=net7 / tot7 if tot7 else np.nan, flip=float(flip),
                pcr=put / call if call else np.nan, pcr7=put7 / call7 if call7 else np.nan, F=F0, gex_usd=net)


def build(sym: str) -> pl.DataFrame:
    c = chains(sym)
    days = sorted(c["date"].unique().to_list())
    prev = pl.DataFrame({"date": days[1:], "pdate": days[:-1]})
    o = oi(sym).join(prev, on="date", how="inner")
    # 前一交易日的链：隐含波动率、T（再减 1 个交易日的时间可忽略）、最近到期的平价远期
    F0 = (c.sort("expiration").group_by("date", maintain_order=True).agg(pl.col("F").first().alias("F0"))
          .rename({"date": "pdate"}))
    j = (o.join(c.rename({"date": "pdate"}), on=["pdate", "expiration", "strike", "right"], how="inner")
         .join(F0, on="pdate").with_columns((pl.col("expiration") - pl.col("date")).dt.total_days().alias("dte"))
         .filter(pl.col("dte") >= 0))
    rows = []
    for (t,), g in j.group_by(["date"], maintain_order=True):
        rows.append(dict(date=t, n=len(g), **day_feats(g)))
    return pl.DataFrame(rows).sort("date")


def main():
    for sym in sys.argv[1:] or ["SPY", "IWM"]:
        d = build(sym)
        d.write_parquet(OUT / f"gex_{sym}.parquet")
        print(sym, d.shape, d["date"].min(), d["date"].max())
        print(d.describe())


if __name__ == "__main__":
    main()
