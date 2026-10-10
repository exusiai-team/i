"""策略用的定价工具（不是框架规矩）：Black-76、向量化二分反解 IV、put Δ、put-call 平价远期，以及在链上算远期。
与旧 opt/chain.py、intraday/iq.py 同一算法：IV 二分 60 次、区间 [1e-3, 5]；远期 = |C − P| 最小的 5 个行权价上 K + (C − P)/df 的中位数。"""
from __future__ import annotations

import numpy as np
import polars as pl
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


# ---- 链上的工具（输入是 MarketView 给的链：expiration / strike / right / bid / ask）----
def expiry_cols(ch, E):
    """链里到期 E 的几列转成 numpy（行序不变）：行权价、是否 call、bid、ask。之后的计算都在 numpy 上做，
    避免在几百行的小表上反复 filter / sort / pivot（每次 polars 调用有约 0.1 ms 的固定开销，回测里要调几万次）。"""
    c = ch.filter(pl.col("expiration") == E)
    return c["strike"].to_numpy(), (c["right"] == "C").to_numpy(), c["bid"].to_numpy(), c["ask"].to_numpy()


def chain_forward(ch, E, df: float) -> float:
    """链里到期 E 的平价远期（两边都要有效双边报价）。"""
    return forward_from_cols(*expiry_cols(ch, E), df)


def forward_from_cols(K, call, b, a, df: float) -> float:
    """同一行权价的 call / put 各取第一行，行权价按在链里首次出现的顺序排（parity_forward 的并列按这个顺序取）；
    等价于按 right 透视再丢掉缺一边的行权价，但不走 pivot。"""
    ok = (b > 0) & (a > b)
    K, call, mid = K[ok], call[ok], ((b + a) / 2)[ok]
    uk, first = np.unique(K, return_index=True)
    side = {}
    for name, m in (("C", call), ("P", ~call)):
        ks, j = np.unique(K[m], return_index=True)
        v = np.full(len(uk), np.nan)
        v[np.searchsorted(uk, ks)] = mid[m][j]
        side[name] = v
    order = np.argsort(first, kind="stable")
    return parity_forward(uk[order], side["C"][order], side["P"][order], df)
