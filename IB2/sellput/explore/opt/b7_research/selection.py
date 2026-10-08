"""方向 1：同信号下的局部选腿。只改 IWM 流两条腿怎么挑，开仓日/到期日/门槛/尾部预算全部沿用 B4/B4X。

预注册变体（不多于 4 个，含原规则）：
  V0 orig        原规则（strat.vertical），必须与缓存交易逐位一致
  V1 credit      短腿只在原短腿及更虚值的 2 个挂牌行权价内、长腿在原长腿 ±2 个挂牌行权价内联合搜索，
                 目标 = 中间价 ±0.5 半价差成交的净收入 / 最大亏损（回测口径）
  V2 credit_cons 同 V1，但目标用保守对手价（卖 bid、买 ask）
  V3 long_only   短腿不动，只在长腿 ±2 个挂牌行权价内搜索，目标同 V1
所有变体的共同约束（决策当时可得的数据）：候选短腿 |Δ| ≤ 原短腿 |Δ|、在 delta 容差 0.08 内、bid > 0、Δ 非 NaN；
每个候选在 B4X 全部 IWM 跌幅情景的“到期内在价值 / 最大亏损”都不比原选腿更差（不换成更近平值、更宽尾部）；
净收入/最大亏损至少比原选腿高 2%（相对）才换，否则保留原选择。长腿 bid 为 0 也保留（远端保护腿）。
"""
from __future__ import annotations

import gc
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path[:0] = [str(OPT)]

import strat  # noqa: E402
from bt import COLS, Book, Leg  # noqa: E402

_ORIG_VERTICAL = strat.vertical      # gen_trades 会临时替换 strat.vertical，基准选腿必须用导入时的原函数
TOL = 0.08
MIN_GAIN = 0.02
EPS = 1e-9
VARIANTS = ("V0", "V1", "V2", "V3")
STATS: dict = {}          # variant -> {"days": n, "changed": n}


def _scen_drops() -> tuple:
    import strategy as S
    return tuple(d for d, _ in S.tail_scen("B4X"))


def _pay(ks, kl, spot, drops):
    """1 组价差在各 IWM 跌幅情景的到期内在价值（美元，负 = 亏，不含权利金）。"""
    return np.array([100.0 * (max(kl - spot * (1 - d), 0.0) - max(ks - spot * (1 - d), 0.0)) for d in drops])


def _fill(bid_s, ask_s, mid_s, bid_l, ask_l, mid_l, slip):
    """1 组卖价差的净收入（美元，>0 收到）。"""
    return 100.0 * ((mid_s - slip * (ask_s - bid_s) / 2) - (mid_l + slip * (ask_l - bid_l) / 2))


def _cand(day, E):
    puts = day.filter((pl.col("expiration") == E) & (pl.col("right") == "P")).sort("strike")
    return puts


def make_vertical(variant: str, spot_of, relax: bool = False):
    """返回与 strat.vertical 同签名的选腿函数。spot_of(t) 给决策日标的收盘价。"""
    if variant == "V0":
        return _ORIG_VERTICAL
    slip = 1.0 if variant == "V2" else 0.5
    drops = _scen_drops()
    stats = STATS.setdefault(variant + ("_relax" if relax else ""), {"days": 0, "changed": 0, "shorts_moved": 0})

    def vertical(b: Book, t, E, right, delta, width_pct):
        assert right == "P"
        base = _ORIG_VERTICAL(b, t, E, right, delta, width_pct)
        if base is None:
            return None
        puts = _cand(b.by_date[t], E)
        K = puts["strike"].to_numpy()
        ks0, kl0 = base[0].strike, base[1].strike
        i_s0 = int(np.where(np.abs(K - ks0) < 1e-9)[0][0])
        i_l0 = int(np.where(np.abs(K - kl0) < 1e-9)[0][0])
        row = lambda i: puts.row(int(i), named=True)
        s0 = row(i_s0)
        spot = spot_of(t)
        pay0 = _pay(ks0, kl0, spot, drops)
        l0 = row(i_l0)
        cr0 = _fill(s0["bid"], s0["ask"], s0["mid"], l0["bid"], l0["ask"], l0["mid"], slip)
        risk0 = 100.0 * (ks0 - kl0) - cr0
        if risk0 <= 0 or cr0 <= 0:
            return base
        ratio0 = pay0 / risk0
        d0 = abs(s0["delta"])
        best, best_v = (i_s0, i_l0), cr0 / risk0
        shorts = [i_s0] if variant == "V3" else [i for i in range(i_s0, max(i_s0 - 3, -1), -1)]
        if relax:                                 # 仅诊断：去掉 delta/情景约束，短腿可向两侧移 2 格，看约束到底挡掉了什么
            shorts = list(range(max(i_s0 - 2, 0), min(i_s0 + 3, len(K))))
        for i in shorts:
            s = row(i)
            if not (s["bid"] > 0 and np.isfinite(s["delta"])):
                continue
            if abs(abs(s["delta"]) - delta) > TOL or (not relax and abs(s["delta"]) > d0 + EPS):
                continue
            for j in range(max(i_l0 - 2, 0), min(i_l0 + 3, len(K))):
                if K[j] >= K[i] - 1e-9:
                    continue
                l = row(j)
                cr = _fill(s["bid"], s["ask"], s["mid"], l["bid"], l["ask"], l["mid"], slip)
                risk = 100.0 * (K[i] - K[j]) - cr
                if cr <= 0 or risk <= 0:
                    continue
                if not relax and np.any(_pay(K[i], K[j], spot, drops) / risk < ratio0 - EPS):
                    continue                      # 情景每美元风险的损失比原选腿更大
                if cr / risk > best_v * (1 + 1e-12):
                    best, best_v = (i, j), cr / risk
        stats["days"] += 1
        if best != (i_s0, i_l0) and best_v >= cr0 / risk0 * (1 + MIN_GAIN):
            stats["changed"] += 1
            stats["shorts_moved"] += best[0] != i_s0
            return [Leg(E, "P", float(K[best[0]]), -1), Leg(E, "P", float(K[best[1]]), 1)]
        return base

    return vertical


def gen_trades(b: Book, cfg: dict, vertical) -> list:
    """final.gen_trades 的逐行等价（不落缓存），只把选腿函数换成 vertical。"""
    saved = strat.vertical
    strat.vertical = vertical
    try:
        out = []
        for t in b.dates:
            legs = strat.build(b, t, cfg["spec"])
            tr = b.open(t, legs) if legs else None
            if tr is None or tr.cost0 >= 0:
                continue
            P = b.path(tr)
            if not P["dates"]:
                continue
            x = b.realize(tr, P, **cfg["rule"])
            x.info = {}
            out.append(x)
        return out
    finally:
        strat.vertical = saved


def load_iwm_book(off, slip: float, sym: str = "IWM") -> Book:
    """读 opt/_enriched 的链（只读），不调用 books.enriched（它可能重写缓存）。"""
    p = off.data.ENRICHED / f"{sym}_dte50.parquet"
    q = pl.read_parquet(p, columns=COLS)
    settle = {r["date"]: float(r["close"]) for r in off.yf_daily(sym).iter_rows(named=True)}
    b = Book(q, settle, fee=0.65, slip=slip)
    del q
    gc.collect()
    return b


def provider(off, variant: str):
    """替换 off.gen_trades_cached：IWM 流用变体选腿，其余（SPY）仍读缓存。"""
    relax = variant.endswith("r")            # "V1r" = 去掉约束的诊断，不是可采纳的变体
    variant = variant.rstrip("r")
    orig = off.gen_trades_cached
    books: dict = {}
    memo: dict = {}

    def cached(cfg, slip=0.5):
        if cfg["sym"] != "IWM" or variant == "V0":
            return orig(cfg, slip)
        key = (repr(sorted(cfg["spec"].items())), repr(sorted(cfg["rule"].items())), slip)
        if key not in memo:
            if slip not in books:
                books[slip] = load_iwm_book(off, slip)
            b = books[slip]
            memo[key] = gen_trades(b, cfg, make_vertical(variant, lambda t: b.settle[t], relax))
        return list(memo[key])

    return cached
