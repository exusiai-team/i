"""平仓规则：rule(ctx) → 平仓的数组下标或 None（ctx 来自 isim._ctx）。

所有触发都要连续 CONFIRM 分钟成立才算（防一笔坏报价误触发，TODO 四"报价 N 分钟内更新过才算"的近似），
在第 CONFIRM 分钟按当分钟盘口平。开仓后 GRACE 分钟内不触发；尾盘开仓（当天剩 < 30 分钟）从下一交易日开盘起算。
  hold            持有到期（到期日 15:50 按 IBKR 规则处理）
  tE_HHMM         到期日 HH:MM 平掉
  sl_k            亏损 ≥ k × 权利金（按平仓价算）就平；slE_k 只在到期日生效
  uz_z            平价远期 F ≤ 短腿 × (1 + z) 就平（标的跌到离短腿 z 以内）；uzE_z 只在到期日生效
  tp_p            赚到权利金的 p 就平
  gap_z           到期日（以及中间各日）09:35 若 F ≤ 短腿 × (1 + z) 就平，否则持有
  cs_k            收盘停损（PR #15 的 stop2）：到期前开仓日之后的某个 16:00，按平仓价亏损 ≥ k × 权利金就在那一分钟平；
                  只看收盘、不连续确认，与 EOD 的 g_lib.state / to_trade 同一规则（持有 1 天的仓位不触发）
  ct_p            收盘止盈：同 cs_k 的那些 16:00，赚到权利金的 p 就平（EOD 的 Stream.tp 口径）
多个规则取最早触发：make("ct_0.3+cs_2.0")
"""
from __future__ import annotations

import numpy as np

import iq

CONFIRM = 2
GRACE = 5


def _first(mask: np.ndarray, start: int) -> int | None:
    m = mask.copy()
    m[:start] = False
    if CONFIRM > 1:
        run = np.convolve(m.astype(int), np.ones(CONFIRM, int), "full")[:len(m)]
        hit = np.where(run >= CONFIRM)[0]
    else:
        hit = np.where(m)[0]
    return int(hit[0]) if len(hit) else None


def _e0(c):
    return int(c["p"]["off"][c["p"]["H"]])


def _start(c):
    """开仓日剩不到 30 分钟（尾盘开仓）就从下一交易日开盘起算，否则开仓后 GRACE 分钟起算。"""
    off = c["p"]["off"]
    return int(off[1]) if off[1] < 30 else GRACE


def make(name: str):
    if name == "hold":
        return None
    if "+" in name:
        fs = [make(n) for n in name.split("+")]

        def first(c):
            ks = [k for k in (f(c) for f in fs if f is not None) if k is not None]
            return min(ks) if ks else None
        return first
    kind, arg = name.split("_", 1)
    if kind == "tE":
        mi = iq.mi_of(f"{arg[:2]}:{arg[2:]}")
        return lambda c: _e0(c) + mi
    x = float(arg)
    if kind in ("sl", "slE"):
        def f(c):
            gain = (c["close"] - c["cost0"]) / c["credit"]
            return _first(np.nan_to_num(gain, nan=0.0) <= -x, _e0(c) if kind == "slE" else _start(c))
        return f
    if kind in ("uz", "uzE"):
        def f(c):
            F = np.nan_to_num(c["F"].astype(float), nan=np.inf)
            return _first(F <= c["p"]["Ks"] * (1 + x), _e0(c) if kind == "uzE" else _start(c))
        return f
    if kind == "tp":
        def f(c):
            gain = (c["close"] - c["cost0"]) / c["credit"]
            return _first(np.nan_to_num(gain, nan=-9.0) >= x, _start(c))
        return f
    if kind in ("cs", "ct"):
        def f(c):
            off, H = c["p"]["off"], c["p"]["H"]
            for k in range(1, H):
                i = int(off[k + 1]) - 1
                g = (c["close"][i] - c["cost0"]) / c["credit"]
                if np.isfinite(g) and (g <= -x if kind == "cs" else g >= x):
                    return i
            return None
        return f
    if kind == "gap":
        mi = iq.mi_of("09:35")

        def f(c):
            off, H = c["p"]["off"], c["p"]["H"]
            for k in range(1, H + 1):
                i = int(off[k]) + mi
                if i < len(c["F"]) and np.isfinite(c["F"][i]) and c["F"][i] <= c["p"]["Ks"] * (1 + x):
                    return i
            return None
        return f
    raise ValueError(name)


FAMILIES = {
    "hold": ["hold"],
    "tE": [f"tE_{t}" for t in ("0935", "1000", "1100", "1200", "1300", "1400", "1500", "1530", "1545")],
    "sl": [f"sl_{k}" for k in (0.5, 1.0, 1.5, 2.0, 3.0, 5.0)],
    "slE": [f"slE_{k}" for k in (0.5, 1.0, 1.5, 2.0, 3.0, 5.0)],
    "uz": [f"uz_{z}" for z in (-0.01, -0.005, 0.0, 0.0025, 0.005, 0.01)],
    "uzE": [f"uzE_{z}" for z in (-0.01, -0.005, 0.0, 0.0025, 0.005, 0.01)],
    "tp": [f"tp_{p}" for p in (0.5, 0.7, 0.8, 0.9, 0.95)],
    "gap": [f"gap_{z}" for z in (-0.01, -0.005, 0.0, 0.005, 0.01)],
}
ALL = [r for v in FAMILIES.values() for r in v]
