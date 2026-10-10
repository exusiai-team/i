"""策略用的定价工具（不是框架规矩）：Black-76、向量化二分反解 IV、put Δ、put-call 平价远期。
与旧 opt/chain.py、intraday/iq.py 同一算法：IV 二分 60 次、区间 [1e-3, 5]；远期 = |C − P| 最小的 5 个行权价上 K + (C − P)/df 的中位数。"""
from __future__ import annotations

import numpy as np
from scipy.special import ndtr


def black76(F, K, T, sig, is_call):
    s = sig * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * s * s) / s
    c = F * ndtr(d1) - K * ndtr(d1 - s)
    return np.where(is_call, c, c - (F - K)) if np.ndim(c) else (c if is_call else c - (F - K))


def implied_vol(price, F, K, T, is_call, lo=1e-3, hi=5.0, iters=60):
    """未贴现价格下的 IV；低于内在价值或无效 → NaN。"""
    price, F, K, T, is_call = np.broadcast_arrays(*(np.asarray(x, float) for x in (price, F, K, T)), np.asarray(is_call))
    intrinsic = np.where(is_call, np.maximum(F - K, 0), np.maximum(K - F, 0))
    ok = (price > intrinsic + 1e-9) & (T > 0) & (price > 0)
    sq, lnFK, FK = np.sqrt(T), np.log(F / K), F - K
    a, b = np.full(price.shape, lo), np.full(price.shape, hi)
    for _ in range(iters):
        m = 0.5 * (a + b)
        s = m * sq
        d1 = (lnFK + 0.5 * s * s) / s
        c = F * ndtr(d1) - K * ndtr(d1 - s)
        up = np.where(is_call, c, c - FK) > price
        b = np.where(up, m, b)
        a = np.where(up, a, m)
    iv = 0.5 * (a + b)
    iv[~ok | (iv >= hi * 0.999)] = np.nan
    return iv


def put_delta(F, K, T, iv):
    s = np.asarray(iv, float) * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(F / np.asarray(K, float)) + 0.5 * s * s) / s
    return ndtr(d1) - 1


def parity_forward(K, call_mid, put_mid, df: float) -> float:
    K, c, p = (np.asarray(x, float) for x in (K, call_mid, put_mid))
    ok = np.isfinite(c) & np.isfinite(p)
    if not ok.any():
        return float("nan")
    K, cp = K[ok], (c - p)[ok]
    i = np.argsort(np.abs(cp), kind="stable")[:5]
    return float(np.median(K[i] + cp[i] / df))
