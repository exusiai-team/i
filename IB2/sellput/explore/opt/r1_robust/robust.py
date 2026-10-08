"""R1 邻域评分：一个配置的"附近"表现，而不只是它这一个点。

B4 的权重是在同一段样本上挑出来的点最优：权重独立 ±10% 扰动，99% 的抽样 Calmar 变差（audit_B.csv），
$1M 下 95% 的抽样回撤比 B4 深。点上的回撤带选择偏差，所以比较候选时同时看邻域。

邻域 = n 次抽样，每次：每条流权重 × exp(σ·N(0,1))、尾部上限整体 × U(1−c, 1+c)。
所有候选用同一组随机数（common random numbers，种子固定、按流名取数），差异只来自配置本身。
权重扰动按流名生成：新增的流各自有独立随机数，旧流的随机数不因为增删流而改变。
"""
from __future__ import annotations

import hashlib

import numpy as np

from lib import Gates, S, metrics, run

SIGMA, CAPJIT, N = 0.10, 0.05, 40


def _z(name: str, i: int) -> float:
    h = int(hashlib.md5(f"{name}|{i}".encode()).hexdigest()[:12], 16)
    return float(np.random.default_rng(h).standard_normal())


def _u(i: int) -> float:
    return float(np.random.default_rng(10_000 + i).uniform(-1, 1))


def draws(weights: dict, n=N, sigma=SIGMA, capjit=CAPJIT):
    """[(weights_i, capscale_i)]，第 0 个是原点。"""
    out = [(dict(weights), 1.0)]
    for i in range(1, n):
        out.append(({k: v * np.exp(sigma * _z(k, i)) for k, v in weights.items()}, 1.0 + capjit * _u(i)))
    return out


def scale_caps(caps, k):
    if caps is None:
        return None
    if isinstance(caps, dict):
        return {wd: tuple(c * k for c in v) for wd, v in caps.items()}
    return tuple(c * k for c in caps)


def eval_point(defs, weights, slip, capital, gates=Gates(), scen=None, caps=None, capscale=1.0, trades_fn=None):
    scen = S.tail_scen("B4") if scen is None else scen
    caps = S.TAIL_CAP["B4"] if caps is None else caps
    eq, done, cut = run(defs, weights, slip, capital, gates, scen, scale_caps(caps, capscale))
    return metrics(eq)


def neighbourhood(defs, weights, slip=0.5, capital=25_000, gates=Gates(), scen=None, caps=None, n=N):
    """返回 (原点 metrics, [邻域 metrics…])。"""
    res = [eval_point(defs, w, slip, capital, gates, scen, caps, k) for w, k in draws(weights, n)]
    return res[0], res[1:]


def summarise(point: dict, nb: list[dict]) -> dict:
    a = lambda k: np.array([m[k] for m in nb])  # noqa: E731
    return dict(cagr=point["cagr"], dd=point["dd"], calmar=point["calmar"], REP=point["REP"],
                nb_cagr_med=float(np.median(a("cagr"))), nb_dd_med=float(np.median(a("dd"))),
                nb_dd_p10=float(np.quantile(a("dd"), 0.10)), nb_calmar_med=float(np.median(a("calmar"))),
                nb_calmar_p10=float(np.quantile(a("calmar"), 0.10)),
                nb_IS_calmar_med=float(np.median(a("IS") / -a("IS_dd"))), nb_REP_med=float(np.median(a("REP"))))
