"""方向 5：期限匹配的保护 put 叠加层（先证明保险有用，不借保护放大短仓）。

保护腿 = 每周五买入 1 张 IWM put（到期日历 DTE 在窗口内、行权价 = 收盘价 × (1 − 价外幅度)、按 ask 侧滑点成交），
持有 5 个交易日后下一个周五按 bid 侧滑点卖出（新一笔同日再买），全程逐日按真实 EOD mid 盯市，佣金 $0.65/张。
每笔借方 = 上一日组合权益的 1%（整数张）。保护腿不进入 B4 的尾部预算，所以 B4 的开仓、张数与基线完全相同：
组合权益 = 基线权益 + 保护腿累计损益。不借保护释放尾部预算，也不加杠杆。

预注册 4 个变体：(DTE 窗口, 价外幅度) ∈ {(10–14, 7%), (10–14, 10%), (17–25, 7%), (17–25, 10%)}。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

from bt import Leg  # noqa: E402

BUDGET = 0.01
HOLD = 5
VARIANTS = {"P1": ((10, 14), 0.07), "P2": ((10, 14), 0.10), "P3": ((17, 25), 0.07), "P4": ((17, 25), 0.10)}


def gen(b, window, otm):
    """每个周五一笔保护腿；返回 [Trade]（pnl 为每张美元）。"""
    lo, hi = window
    out = []
    for t in b.dates:
        if t.weekday() != 4:
            continue
        E = b.expiry(t, (lo + hi) // 2, lo, hi)
        if E is None or t not in b.settle:
            continue
        r = b.by_strike(t, E, "P", b.settle[t] * (1 - otm))
        if r is None:
            continue
        tr = b.open(t, [Leg(E, "P", float(r["strike"]), 1)], risk="debit")
        if tr is None or tr.cost0 <= 0:
            continue
        P = b.path(tr)
        if len(P["dates"]) <= HOLD:
            continue
        x = b.realize(tr, P, exit_on=lambda k, P: k >= HOLD)
        mid0 = sum(l.qty * float(q["mid"]) for l, q in zip(tr.legs, tr.info["legs0"])) * b.mult
        j = len(x.dates) - 1
        x.info = {"strike": r["strike"], "E": E, "slip_open": tr.cost0 - mid0,      # 台账用：相对 mid 的滑点（美元/组）
                  "slip_close": float(P["mark"][j] - P["close"][j]) if x.exit == "signal" else 0.0}
        out.append(x)
    return out


def overlay(base_dates, base_equity, prot, capital):
    """base_*：基线逐日权益（美元）。返回 (组合权益, 保险费合计, 每笔 (t0, 张数, 总损益))。

    旧口径，仅供复现 2026-09-29 首轮结果：开仓日或损益日不在 base_dates 里会被静默跳过（漏账）。
    纠错后的会计用 accounting.simulate（完整日历、缺日报错）。"""
    ix = {d: i for i, d in enumerate(base_dates)}
    pnl = np.zeros(len(base_dates))
    cum = 0.0
    per = []
    for tr in prot:
        i0 = ix.get(tr.t0)
        if i0 is None:
            continue
        prev = (base_equity[i0 - 1] if i0 > 0 else capital) + pnl[:i0].sum()
        u = float(np.floor(BUDGET * prev / tr.risk))
        if u <= 0:
            continue
        tot = 0.0
        for d, v in zip(tr.dates, tr.pnl):
            j = ix.get(d)
            if j is not None:
                pnl[j] += u * v
                tot += u * v
        per.append((tr.t0, u, tot))
    return base_equity + np.cumsum(pnl), per
