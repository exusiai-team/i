"""配对统计（亮点"统计上站得住"）：逐周收益差的循环分块自助抽样、按试验次数打折的 deflated Sharpe。
与旧 intraday/s26_spec.py 同一公式；块长、次数、种子在 spec。"""
from __future__ import annotations

import math

import numpy as np

from scripts import spec
from scripts.evaluate.metrics import weekly_returns

GAMMA = 0.5772156649


def block_boot(x: np.ndarray) -> np.ndarray:
    k = len(x)
    rng = np.random.default_rng(spec.SEED)
    nblk = -(-k // spec.BOOT_BLOCK)
    s = rng.integers(0, k, (spec.BOOT_N, nblk))
    idx = (s[:, :, None] + np.arange(spec.BOOT_BLOCK)) % k
    return x[idx.reshape(spec.BOOT_N, -1)[:, :k]].mean(axis=1)


def dsr(x: np.ndarray, n: int) -> float:
    from scipy import stats as st         # 导入要 0.5–0.6 s：只在用到时导入，run / build / bitcheck 不付（#107 记录 5）
    T = len(x)
    sr = x.mean() / x.std(ddof=1)
    g3, g4 = st.skew(x), st.kurtosis(x, fisher=False)
    emax = 0.0 if n <= 1 else math.sqrt(1 / (T - 1)) * (
        (1 - GAMMA) * st.norm.ppf(1 - 1 / n) + GAMMA * st.norm.ppf(1 - 1 / (n * math.e)))
    return float(st.norm.cdf((sr - emax) * math.sqrt(T - 1) / math.sqrt(1 - g3 * sr + (g4 - 1) / 4 * sr ** 2)))


def pair(a, b, n_trials: int) -> dict:
    """a、b 两个回测结果的逐周收益差 a − b（只取两边都有的周）。"""
    wa = weekly_returns(a.equity, a.capital)
    wb = weekly_returns(b.equity, b.capital)
    j = wa.join(wb, on="week", suffix="_b")
    x = (j["ret"] - j["ret_b"]).to_numpy()
    if not len(x) or not np.any(x):
        return dict(weeks=len(x), p_boot=None, ann_p5=None, ann_p50=None, ann_p95=None, dsr=None, n_trials=n_trials)
    m = block_boot(x)
    q = np.percentile(m * 52, (5, 50, 95))
    d = dsr(x, n_trials) if len(x) > 2 and x.std(ddof=1) > 0 else None
    return dict(weeks=len(x), p_boot=float((m > 0).mean()), ann_p5=float(q[0]), ann_p50=float(q[1]), ann_p95=float(q[2]),
                dsr=d, n_trials=n_trials)
