"""策略用的定价工具（不是框架规矩）：Black-76、向量化二分反解 IV、put Δ、put-call 平价远期，以及在链上算远期。
IV 区间 [1e-3, 5]，Newton 反解（早先与旧 opt/chain.py、intraday/iq.py 同为二分 60 次，结果差 1e-13 量级）；远期 = |C − P| 最小的 5 个行权价上 K + (C − P)/df 的中位数。"""
from __future__ import annotations

import numpy as np
import polars as pl
from scipy.special import ndtr


def black76(F, K, T, sig, is_call):
    s = sig * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * s * s) / s
    c = F * ndtr(d1) - K * ndtr(d1 - s)
    return np.where(is_call, c, c - (F - K)) if np.ndim(c) else (c if is_call else c - (F - K))


NEWTON_ITERS = 30
_INV_SQRT_2PI = 1 / np.sqrt(2 * np.pi)


def implied_vol(price, F, K, T, is_call, lo=1e-3, hi=5.0, iters=60):
    """未贴现价格下的 IV，区间 [lo, hi]；低于内在价值、无效或 ≥ 0.999·hi → NaN，真值低于 lo 给 lo。
    Newton 迭代总波动 s = σ√T，从价格对 s 的拐点 s* = √(2|ln F/K|) 出发（Manaster–Koehler：拐点左凸右凹，
    从这里出发单调收敛；夹到 [lo, hi] 后仍单调），一般 4–8 步到机器精度。早先是 60 步二分，每步十几个 ufunc，
    SOXL 每天只反解 1 个 ATM 价也要跑满 60 步（#107 第 2 轮：与二分相差 1e-13 量级）。
    NEWTON_ITERS 步内没收敛的元素（vega 下溢的极深虚值）退回 iters 步二分。"""
    price, F, K, T, is_call = np.broadcast_arrays(*(np.asarray(x, float) for x in (price, F, K, T)), np.asarray(is_call))
    intrinsic = np.where(is_call, np.maximum(F - K, 0), np.maximum(K - F, 0))
    ok = (price > intrinsic + 1e-9) & (T > 0) & (price > 0)
    iv = np.full(price.shape, np.nan)
    if not ok.any():
        return iv
    price, F, K, T, call = price[ok], F[ok], K[ok], T[ok], is_call[ok]
    sq, x = np.sqrt(T), np.log(F / K)
    slo, shi = lo * sq, hi * sq
    # 对虚值一侧反解：时间价值 = 价格 − 内在价值（平价下 call / put 相同），实值期权不必在"内在价值 + 一点时间价值"上相减，
    # 否则 s 在 1e-13 上抖、判不了收敛
    tv, q = price - intrinsic[ok], np.where(x <= 0, 1.0, -1.0)
    s = np.sqrt(2 * np.abs(x))
    s = np.clip(np.where(s > 0, s, np.sqrt(2 * np.pi) * tv / F), slo, shi)        # 平值时拐点在 0：用 Brenner–Subrahmanyam 近似起步
    conv = np.zeros(len(s), bool)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        for _ in range(NEWTON_ITERS):
            d1 = x / s + 0.5 * s
            f = q * (F * ndtr(q * d1) - K * ndtr(q * (d1 - s)))
            nxt = s - (f - tv) / (F * np.exp(-0.5 * d1 * d1) * _INV_SQRT_2PI)
            nxt = np.clip(np.where(np.isnan(nxt), s, nxt), slo, shi)                  # vega 下溢 → ±inf 夹到边界，0/0 原地不动
            conv = np.abs(nxt - s) <= 1e-11 * nxt                                      # 二次收敛：步长 < 1e-11 时误差已到 1e-22
            s = nxt
            if conv.all():
                break
    v = s / sq
    if not conv.all():
        bad = ~conv
        v[bad] = _iv_bisect(price[bad], F[bad], K[bad], T[bad], call[bad], lo, hi, iters)
    v[v >= hi * 0.999] = np.nan
    iv[ok] = v
    return iv


def _iv_bisect(price, F, K, T, call, lo, hi, iters):
    """implied_vol 的二分后备（输入已是有效元素）：[lo, hi] 上二分 iters 次取中点。"""
    sq, lnFK, FK = np.sqrt(T), np.log(F / K), F - K
    a, b = np.full(price.shape, lo), np.full(price.shape, hi)
    m, s, d1, d2 = (np.empty(price.shape) for _ in range(4))
    up, dn = np.empty(price.shape, bool), np.empty(price.shape, bool)
    allc, allp = bool(call.all()), not call.any()
    for _ in range(iters):
        np.multiply(np.add(a, b, out=m), 0.5, out=m)                         # m = 0.5 * (a + b)
        np.multiply(m, sq, out=s)
        np.divide(np.add(lnFK, np.multiply(np.multiply(s, 0.5, out=d1), s, out=d1), out=d1), s, out=d1)   # (lnFK + 0.5·s·s) / s
        np.subtract(d1, s, out=d2)
        c = np.subtract(np.multiply(F, ndtr(d1, out=d1), out=d1), np.multiply(K, ndtr(d2, out=d2), out=d2), out=d1)
        if allc:
            np.greater(c, price, out=up)
        elif allp:
            np.greater(np.subtract(c, FK, out=c), price, out=up)
        else:
            np.greater(np.where(call, c, c - FK), price, out=up)
        np.copyto(b, m, where=up)
        np.copyto(a, m, where=np.logical_not(up, out=dn))
    return 0.5 * (a + b)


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
    return _median(K[i] + cp[i] / df)


def _median(x) -> float:
    """= np.median（最多几个元素：中间一个，偶数个时中间两个从 0.0 起相加再除以 2，同 numpy 的求和与 mean），快约 10 倍。"""
    v = np.sort(x)
    n = len(v)
    if n == 0:
        return float("nan")
    h = n // 2
    return float(v[h]) if n % 2 else float((0.0 + v[h - 1] + v[h]) / 2)


def _first_rows(K):
    """K 不降时 = np.unique(K, return_index=True)：各值与它第一次出现的位置。"""
    st = np.flatnonzero(np.concatenate(([True], K[1:] != K[:-1]))) if len(K) else np.zeros(0, np.intp)
    return K[st], st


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
    srt = bool(np.all(K[1:] >= K[:-1]))           # 分钟快照按行权价排好：不用 unique / argsort（结果相同）
    uniq = _first_rows if srt else (lambda x: np.unique(x, return_index=True))
    uk, first = uniq(K)
    side = {}
    for name, m in (("C", call), ("P", ~call)):
        ks, j = uniq(K[m])
        v = np.full(len(uk), np.nan)
        v[np.searchsorted(uk, ks)] = mid[m][j]
        side[name] = v
    if srt:
        return parity_forward(uk, side["C"], side["P"], df)
    order = np.argsort(first, kind="stable")
    return parity_forward(uk[order], side["C"][order], side["P"][order], df)
