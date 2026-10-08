"""IBKR 到期处理（U 的到期口径 MIN_0.25%）：持有到期的 put 价差在到期日要不要动、动多少。

规则（IBKR：美股期权行权 / 被指派 $0 佣金，OCC 对价内 ≥ $0.01 自动行权；到期后保证金不足会被强平）
  两腿都价外：任其作废，零成本。两腿都价内：任其自动行权、被指派，股票对冲，零成本（最大亏损回测已计）。
  S 在两行权价之间（K_l < S < K_s）或离短腿 < b（K_s <= S < K_s·(1+b)）：收盘前只买回短腿，长腿任其作废。
成本模型（每张价差、美元，正 = 多付；S = books.settle_prices，到期日 EOD 盘口 = enriched 缓存里 date == expiration 的 put 行）
  min_b     按 mid + slip·hs 买回短腿（hs = 半价差），+ 佣金；成本 = 100·(价格 − max(K_s − S, 0)) + 佣金。U 用 min_0.0025。
  anchor_b  价格改为 内在价值 + slip·hs。minl_b 同 min_b，但长腿到期日 bid > 0 且卖出收入 > 佣金时也卖出。
  缺盘口（短腿缺行或 ask <= 0）：只记佣金。RUTW 补位单是现金结算的欧式指数期权，成本恒为 0。
账户里的做法：每笔受影响交易的最后一个 pnl 元素减去成本（仓位仍按 tr.risk）。
其余模型（README 旧写法"整单平"、任其交割、盘后钉住风险与下午检查的研究）在 2026-10-08 的代码清理里移除，
见 .agents/notes/implemented/feature/2026-10-05-ibkr-expiry-handling-short-buyback.md。
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import books  # noqa: E402  （opt/，common 已加进 sys.path）


@lru_cache(maxsize=None)
def quotes(sym: str) -> dict:
    """{(到期日, 行权价): (bid, ask)}：只取 date == expiration 的 put 行（到期日 EOD）。"""
    p = books.ENRICHED / f"{sym}_dte{C.UNIVERSE[sym][0]}.parquet"
    q = (pl.scan_parquet(p).filter((pl.col("date") == pl.col("expiration")) & (pl.col("right").cast(pl.Utf8) == "P"))
         .select("expiration", "strike", "bid", "ask").collect())
    return {(e, float(k)): (None if b is None else float(b), None if a is None else float(a))
            for e, k, b, a in q.iter_rows()}


@lru_cache(maxsize=None)
def settle(sym: str) -> dict:
    return books.settle_prices(sym)


def _ok(q) -> bool:
    return q is not None and q[0] is not None and q[1] is not None and q[1] > 0 and q[1] >= q[0] and np.isfinite(q[0]) and np.isfinite(q[1])


def strikes(tr):
    """(短腿行权价, 长腿行权价)：按 qty 符号识别（短 qty < 0），并断言 K_s > K_l（put 价差）。"""
    sh = [l for l in tr.legs if l.qty < 0]
    lo = [l for l in tr.legs if l.qty > 0]
    assert len(sh) == 1 and len(lo) == 1 and sh[0].exp == lo[0].exp, tr.legs
    assert sh[0].strike > lo[0].strike, tr.legs
    return float(sh[0].strike), float(lo[0].strike)


@lru_cache(maxsize=None)
def min_cost(sym: str, E, Ks: float, Kl: float, slip: float, b: float, kind: str) -> tuple:
    """(成本, 是否缺盘口)。kind = min / anchor / minl。RUTW 恒为 0。"""
    if sym == "RUTW":
        return 0.0, False
    S = settle(sym).get(E)
    if S is None or not (Kl < S < Ks or Ks <= S < Ks * (1 + b)):
        return 0.0, False
    fee = books.FEE.get(sym, 0.65)
    q = quotes(sym).get((E, Ks))
    if not _ok(q):
        return fee, True
    iv = max(Ks - S, 0.0)
    hs = (q[1] - q[0]) / 2
    price = iv + slip * hs if kind == "anchor" else (q[0] + q[1]) / 2 + slip * hs
    c = 100 * (price - iv) + fee
    if kind == "minl":
        # MINL：长腿到期日 bid > 0 且卖出收入 > 佣金才卖（价外长腿内在价值 0），否则让它作废
        ql = quotes(sym).get((E, Kl))
        if _ok(ql) and ql[0] > 0:
            proceeds = 100 * ((ql[0] + ql[1]) / 2 - slip * (ql[1] - ql[0]) / 2 - max(Kl - S, 0.0))
            if proceeds > fee:
                c -= proceeds - fee
    return c, False


def adjust(trs, sym, slip, model):
    """model = hold | <min|anchor|minl>_<b>（U = min_0.0025）：持有到期的交易最后一个 pnl 元素减去到期处理成本。"""
    if model == "hold":
        return trs
    kind, b = model.split("_")
    out = []
    for tr in trs:
        if tr.exit == "expiry":
            ks, kl = strikes(tr)
            c = min_cost(sym[tr.info["stream"]], tr.legs[0].exp, ks, kl, slip, float(b), kind)[0]
            if c:
                pnl = tr.pnl.copy()
                pnl[-1] -= c
                tr = replace(tr, pnl=pnl)
        out.append(tr)
    return out
