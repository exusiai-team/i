"""多条收益流组合：各扫描输出的逐日 P&L（每笔 1 美元风险）对齐到统一日历后按风险预算加权。

stream(name) → (pnl, risk) 对齐到 CAL。权重 w_i 的含义：流 i 平均在场风险占总风险资本的比例。
组合日收益 = Σ w_i · pnl_i / mean(risk_i)，即每条流先归一到“平均占用 1 单位资本”。
"""
from __future__ import annotations

import numpy as np
import polars as pl

from data import ENRICHED
from strat import IS_END, OOS_START

_CALS = {}


def _cal(src: str) -> list:
    if src not in _CALS:
        f = {"s01": "SPXW_dte60", "s02": "SPXW_dte60", "s03": "SPXW_dte60", "s04": "VIX_dte120"}[src]
        _CALS[src] = sorted(pl.read_parquet(ENRICHED / f"{f}.parquet", columns=["date"])["date"].unique().to_list())
    return _CALS[src]


_NPZ = {}


def stream(src: str, name: str, cal: list) -> np.ndarray:
    """归一化日收益（占用 1 单位平均风险资本），对齐到 cal；缺的日子记 0。"""
    if src not in _NPZ:
        _NPZ[src] = np.load(f"out/{src}_pnl.npz")
    pnl, risk = _NPZ[src][name]
    r = pnl / risk.mean()
    ix = {d: i for i, d in enumerate(cal)}
    out = np.zeros(len(cal))
    for d, v in zip(_cal(src), r):
        if d in ix:
            out[ix[d]] += v
    return out


def union_cal(*srcs) -> list:
    return sorted(set().union(*[_cal(s) for s in srcs]))


def perf(r: np.ndarray, cal: list, start=None, end=None) -> dict:
    c = np.array(cal)
    m = np.ones(len(c), bool)
    if start:
        m &= c >= start
    if end:
        m &= c <= end
    x = r[m]
    cum = np.cumsum(x)
    dd = (cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min()
    ann = x.mean() * 252
    return {"ann": ann, "mdd": dd, "ratio": ann / -dd if dd < 0 else np.inf,
            "sharpe": x.mean() / x.std() * np.sqrt(252) if x.std() > 0 else np.nan}


def report(r, cal) -> dict:
    out = {}
    for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
        out.update({f"{tag}_{k}": v for k, v in perf(r, cal, a, z).items()})
    return out
