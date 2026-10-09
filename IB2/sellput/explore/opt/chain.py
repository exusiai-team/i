"""期权链加工：put-call parity 反推远期 F，Black-76 反解 IV 与 delta。全部来自真实 EOD 盘口，不建模价格。

一行 = (date, expiration, right, strike) 的收盘盘口。加列：
  mid, T(年, 按日历日/365), F(该 date×expiration 的隐含远期), df(贴现因子), iv, delta(远期 delta，put 为负)
"""
from __future__ import annotations

import numpy as np
import polars as pl
from scipy.special import ndtr

from data import yf_daily


def rates() -> pl.DataFrame:
    """13 周 T-bill（^IRX，%）→ 连续复利近似，按日期 forward-fill。"""
    return yf_daily("^IRX").select("date", (pl.col("close") / 100).alias("r"))


def forwards(df: pl.DataFrame) -> pl.DataFrame:
    """每个 (date, expiration)：取 |C-P| 最小的 5 个行权价，F = K + (C-P)/df 的中位数。两边都要有有效双边报价。"""
    pc = (df.filter((pl.col("bid") > 0) & (pl.col("ask") > pl.col("bid")))
          .with_columns(((pl.col("bid") + pl.col("ask")) / 2).alias("mid"))
          .pivot(on="right", index=["date", "expiration", "strike", "df"], values="mid")
          .drop_nulls(["C", "P"])
          .with_columns((pl.col("C") - pl.col("P")).alias("cp")))
    pc = pc.with_columns(pl.col("cp").abs().rank("ordinal").over("date", "expiration").alias("rk")).filter(pl.col("rk") <= 5)
    return pc.group_by("date", "expiration").agg((pl.col("strike") + pl.col("cp") / pl.col("df")).median().alias("F"))


def _black(F, K, T, sig, is_call):
    s = sig * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * s * s) / s
    d2 = d1 - s
    c = F * ndtr(d1) - K * ndtr(d2)
    p = c - (F - K)
    return np.where(is_call, c, p), d1


CHUNK = 1 << 18      # implied_vol 超过这么多个元素就分块、多线程（ndtr 等 ufunc 放开 GIL）


def implied_vol(price, F, K, T, is_call, lo=1e-3, hi=5.0, iters=60):
    """未贴现价格 price（= mid/df）下的 Black-76 IV，向量化二分。低于内在价值或无效 → nan。
    逐元素独立，分块 + 多线程与整块一次算逐位相同；SPY dte50 EOD（约 700 万个）原来单线程 20 多秒。"""
    price, F, K, T, is_call = np.broadcast_arrays(*(np.asarray(x, dtype=float) for x in (price, F, K, T)), np.asarray(is_call))
    intrinsic = np.where(is_call, np.maximum(F - K, 0), np.maximum(K - F, 0))
    ok = (price > intrinsic + 1e-9) & (T > 0) & (price > 0)
    args = [x.ravel() for x in (price, F, K, T, is_call)]
    n = args[0].size
    if n <= CHUNK:
        iv = _bisect(*args, lo, hi, iters)
    else:
        from concurrent.futures import ThreadPoolExecutor
        import os
        cuts = [(i, min(i + CHUNK, n)) for i in range(0, n, CHUNK)]
        with ThreadPoolExecutor(min(len(cuts), os.cpu_count() or 1)) as ex:
            iv = np.concatenate(list(ex.map(lambda c: _bisect(*(x[c[0]:c[1]] for x in args), lo, hi, iters), cuts)))
    iv = iv.reshape(price.shape)
    iv[~ok | (iv >= hi * 0.999)] = np.nan
    return iv


def _bisect(price, F, K, T, is_call, lo, hi, iters):
    """二分本体。每一步与 _black(F, K, T, m, is_call) 的运算逐个相同，只把不随 m 变的 √T、ln(F/K)、F − K 提到循环外。"""
    sq, lnFK, FK = np.sqrt(T), np.log(F / K), F - K
    a, b = np.full(price.shape, lo), np.full(price.shape, hi)
    for _ in range(iters):
        m = 0.5 * (a + b)
        s = m * sq
        d1 = (lnFK + 0.5 * s * s) / s
        c = F * ndtr(d1) - K * ndtr(d1 - s)
        hi_side = np.where(is_call, c, c - FK) > price
        b = np.where(hi_side, m, b)
        a = np.where(hi_side, a, m)
    return 0.5 * (a + b)


def enrich(df: pl.DataFrame) -> pl.DataFrame:
    """加 mid/T/df/F/iv/delta。T 用日历日（到期日收盘 − 当天收盘），最小 0.5 天。"""
    r = rates()
    df = (df.join(r, on="date", how="left").sort("date")
          .with_columns(pl.col("r").fill_null(strategy="forward").fill_null(0.04))
          .with_columns(((pl.col("expiration") - pl.col("date")).dt.total_days().cast(pl.Float64).clip(0.5, None) / 365)
                        .alias("T"))
          .with_columns((-pl.col("r") * pl.col("T")).exp().alias("df"),
                        ((pl.col("bid") + pl.col("ask")) / 2).alias("mid")))
    df = df.join(forwards(df), on=["date", "expiration"], how="left")
    F, K, T = df["F"].to_numpy(), df["strike"].to_numpy(), df["T"].to_numpy()
    is_call = (df["right"] == "C").to_numpy()
    und = (df["mid"] / df["df"]).to_numpy()
    good = (df["bid"] > 0).to_numpy() & np.isfinite(F)
    iv = np.full(len(df), np.nan)
    iv[good] = implied_vol(und[good], F[good], K[good], T[good], is_call[good])
    s = iv * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(F / K) + 0.5 * s * s) / s
    delta = np.where(is_call, ndtr(d1), ndtr(d1) - 1)
    return df.with_columns(pl.Series("iv", iv), pl.Series("delta", delta)).drop("r")
