"""盘中成交模拟：把 ipaths 的逐分钟路径变成 bt.Trade，并在唯一口径 U 的账户循环里替换 IWM 的 EOD 成交。

成交（每 1 组价差，美元 ×100；与 EOD 的 g_lib.to_trade 同一套记账）：
  开仓  m0 = 两腿 Σqty·mid，h0 = Σ半价差；cost0 = m0 + slip·h0（< 0 = 收到权利金），佣金 2 × $0.65；risk = 宽度 × 100 + cost0。
  盯市  每个持有日按 16:00 的 mid；平仓 = 当分钟 mid ∓ slip·半价差，佣金 2 × $0.65。
  到期  IBKR 规则在 DECIDE（默认 15:50）按当时 0DTE 平价远期 F（≈ 现价）判断：K_l < F < K_s·(1 + 0.25%) 就按当分钟盘口
        （mid + slip·半价差，+ $0.65）买回短腿，长腿按收盘价 S 的内在价值结算；否则两腿都按 S 的内在价值（与 EOD 结算价同源）。
        EOD 版用的是到期日 17:15 盘口与已知收盘价，这里只用 15:50 看得见的信息。
平仓规则 rule(ctx) → 平仓的数组下标或 None（ctx 见 _ctx）。exit 标记为 "i_expiry" / "i_rule"，expiry_rule.adjust 不再扣一次到期成本。
"""
from __future__ import annotations

import json
import pickle
import sys
from dataclasses import replace
from functools import lru_cache

import numpy as np
import polars as pl

import iq

AB = iq.HERE.parent / "ab_xasset"
if str(AB) not in sys.path:
    sys.path.insert(0, str(AB))
import common as C  # noqa: E402
import r3_gapaware as R3  # noqa: E402
import transfer as TR  # noqa: E402
import unified as U  # noqa: E402
import expiry_rule as ER  # noqa: E402
import u_long as L  # noqa: E402
import u_long_select as LS  # noqa: E402  （登记 PR #15 的 L_* 流）
from bt import Leg, Trade  # noqa: E402

OUT = iq.HERE / "out"
FEE = 0.65
BAND = 0.0025
DECIDE = iq.mi_of("15:50")


@lru_cache(maxsize=None)
def paths(kind: str) -> tuple[dict, dict]:
    """{(wd, H, Δ, 宽, mi0): {t0: path}}，{(t0, E, mi0): fwd 记录}"""
    d = pickle.loads((OUT / f"paths_{kind}_IWM.pkl").read_bytes())
    idx: dict = {}
    for p in d["paths"]:
        idx.setdefault((p["wd"], p["H"], round(p["delta"], 2), round(p["width"], 2), p["mi0"]), {})[p["t0"]] = p
    return idx, d["fwd"]


def _ctx(p, F, slip):
    ms = (p["bs"] + p["as"]) / 2
    ml = (p["bl"] + p["al"]) / 2
    m = 100 * (ml - ms).astype(float)
    h = 100 * ((p["as"] - p["bs"]) / 2 + (p["al"] - p["bl"]) / 2).astype(float)
    cost0 = m[0] + slip * h[0]
    return dict(p=p, F=F, m=m, h=h, ms=ms, hs_s=(p["as"] - p["bs"]) / 2, cost0=cost0, credit=-cost0,
                close=m - slip * h, slip=slip, W=(p["Ks"] - p["Kl"]) * 100)


def to_trade(p, F, slip=0.5, rule=None, decide=DECIDE, band=BAND) -> Trade | None:
    c = _ctx(p, F, slip)
    m, cost0 = c["m"], c["cost0"]
    if not (cost0 < 0) or not np.isfinite(cost0):
        return None
    risk = c["W"] + cost0
    off, H = p["off"], p["H"]
    ends = [int(off[k + 1]) - 1 for k in range(H)]          # 开仓日 … 到期前一日的 16:00
    k_exit = None if rule is None else rule(c)
    legs = [Leg(p["E"], "P", p["Ks"], -1), Leg(p["E"], "P", p["Kl"], 1)]
    pnl, prev = [], cost0 + 2 * FEE
    for k in range(H):
        if k_exit is not None and k_exit <= ends[k]:
            pnl.append(c["close"][k_exit] - 2 * FEE - prev)
            return Trade(p["t0"], legs, cost0, risk, list(p["dates"][:k + 1]), np.array(pnl), "i_rule",
                         {"ix": int(k_exit)})
        pnl.append(m[ends[k]] - prev)
        prev = m[ends[k]]
    if k_exit is not None and np.isfinite(c["close"][k_exit]):     # 到期日当天平仓
        pnl.append(c["close"][k_exit] - 2 * FEE - prev)
        return Trade(p["t0"], legs, cost0, risk, list(p["dates"]), np.array(pnl), "i_rule", {"ix": int(k_exit)})
    S, Ks, Kl = p["S"], p["Ks"], p["Kl"]
    i = int(off[H]) + decide
    f = float(F[i]) if i < len(F) else np.nan
    if not np.isfinite(f):
        f = S
    if Kl < f < Ks * (1 + band) and np.isfinite(c["ms"][i]):
        buy = float(c["ms"][i] + slip * c["hs_s"][i])
        final = 100 * (-buy + max(Kl - S, 0.0)) - FEE
        kind = "i_buyback"
    else:
        final = 100 * (-max(Ks - S, 0.0) + max(Kl - S, 0.0))
        kind = "i_expiry"
    pnl.append(final - prev)
    return Trade(p["t0"], legs, cost0, risk, list(p["dates"]), np.array(pnl), kind, {})


def fwd_of(kind, p):
    return paths(kind)[1][(p["t0"], p["E"], p["mi0"])]["F"]


def stream_key(n):
    d = TR._lib().stream_def(n)
    return d["sym"], (d["wd"], d["H"], round(d["delta"], 2), round(d["width"], 2))


@lru_cache(maxsize=None)
def gate_days(key, gate: str) -> frozenset:
    """开仓门槛按哪个收盘算：close = 开仓日收盘（U 的做法；早于收盘开仓时是未来信息）、prev = 前一交易日收盘
    （开仓时一定已知）、union = 两者任一通过（把"盘中还没破 30、收盘才破"的崩盘下午也算进去，对早开仓偏保守）。
    VIX ≤ 30；周五流另要 VIX / VIX3M < 1；持有 ≥ 2 天的流持有期内有 FOMC 不开。"""
    from final import _sig
    lib = TR._lib()
    sig = _sig()
    ds = sorted(sig)
    prev = {d: ds[i - 1] for i, d in enumerate(ds) if i}
    wd, H, _, _ = key

    def ok(s):
        if s is None or (s["vix"] or 99) > 30:
            return False
        return wd != 4 or (s["ts"] is not None and s["ts"] < 1.0)
    out = set()
    for t0, p in paths("entry" if key in _ENTRY_KEYS() else "grid")[0].get((*key, DECIDE), {}).items():
        if H >= 2 and any(t0 < d <= p["E"] for d in lib.FOMC_PATCHED):
            continue
        a, b = ok(sig.get(t0)), ok(sig.get(prev.get(t0)))
        if (gate == "close" and a) or (gate == "prev" and b) or (gate == "union" and (a or b)):
            out.add(t0)
    return frozenset(out)


@lru_cache(maxsize=None)
def _ENTRY_KEYS():
    return frozenset(k[:4] for k in paths("entry")[0])


def swap(trades, sym, slip, kind="grid", mi0=DECIDE, rule=None, rules=None, only=None, gate="close"):
    """把 IWM 流的 EOD 成交换成同一开仓日的盘中成交（同一 VIX / 期限结构 / FOMC 门槛下开的单才换）。
    rules = {stream: rule} 按流指定平仓规则；only = 只换这些流。返回 (新成交, 统计)。缺盘中路径的单保留 EOD。
    gate = prev / union 时 IWM 流的开仓日按 gate_days 重定：不在其中的 EOD 单去掉，多出来的日子直接用盘中路径开。"""
    idx = paths(kind)[0]
    out, st = [], {"swapped": 0, "kept_eod": 0, "dropped": 0, "added": 0, "removed": 0}
    if gate != "close":
        seen = {}
        for x in trades:
            n = x.info["stream"]
            if sym[n] == "IWM":
                seen.setdefault(n, (x.info, set()))[1].add(x.t0)
        keep = []
        for x in trades:
            n = x.info["stream"]
            if sym[n] == "IWM" and x.t0 not in gate_days(stream_key(n)[1], gate):
                st["removed"] += 1
                continue
            keep.append(x)
        for n, (info, have) in seen.items():
            key = stream_key(n)[1]
            for t0 in sorted(gate_days(key, gate) - have):
                p = idx.get((*key, mi0), {}).get(t0)
                y = None if p is None else to_trade(p, fwd_of(kind, p), slip, (rules or {}).get(n, rule))
                if y is not None:
                    keep.append(replace(y, info=dict(info, F0=p["F0"])))
                    st["added"] += 1
        order = {}
        for x in trades:
            order.setdefault(x.info["stream"], len(order))
        trades = sorted(keep, key=lambda x: order[x.info["stream"]])     # 稳定排序：保持各流的抢额度顺序
    for x in trades:
        if x.exit.startswith("i_"):
            out.append(x)
            continue
        n = x.info["stream"]
        s, key = stream_key(n.split("~")[0])
        if sym[n] != "IWM" or (only is not None and n not in only):
            out.append(x)
            continue
        p = idx.get((*key, mi0), {}).get(x.t0)
        if p is None:
            out.append(x)
            st["kept_eod"] += 1
            continue
        y = to_trade(p, fwd_of(kind, p), slip, (rules or {}).get(n, rule))
        if y is None:
            st["dropped"] += 1
            continue
        out.append(replace(y, info=dict(x.info, F0=p["F0"])))
        st["swapped"] += 1
    return out, st


def run(weights, scen, caps, slip=0.5, capital=25_000, cal=None, gates=None, intraday=True, **kw):
    """U.run 的盘中版：R3.build → （换 IWM 成交）→ 剩下的 EOD 单照 U 扣到期成本 → R3.portfolio。"""
    lib = TR._lib()
    tr, sym = R3.build(weights, slip, lib.Gates(basis="patched", **(gates or {})), True)
    st = {}
    if intraday:
        tr, st = swap(tr, sym, slip, **kw)
    tr = ER.adjust(tr, sym, slip, U.EXPIRY)
    spot = U.spot()
    f0 = {x.t0: x.info["F0"] for x in tr if "F0" in x.info}
    if f0:      # 尾部预算的冲击基准价：盘中开仓当天的 IWM 用开仓分钟的平价远期（收盘价那时还不知道）
        spot = {**spot, "IWM": {**spot["IWM"], **f0}}
    eq, done = R3.portfolio(tr, cal or L.cal_long(), capital, spot, sym, scen, caps, U.LOT)
    return eq.with_columns(pl.col("equity") / capital), done, sym, st


def tier_spec(t: str):
    """现行档名（C80G / B4G / B4XG）或 PR #15 新档（new_稳健 / new_进取 / new_放大）→ (权重, 情景, 上限, gates)。"""
    S = TR._lib().S
    if t.startswith("new_"):
        pick = json.loads((C.LONG / "u_long_select_r3.json").read_text(encoding="utf-8"))["pick"][f"FINAL|{t[4:]}"]
        scen, caps = LS.tail_of(pick["mode"])
        return dict(pick["w"]), scen, caps, None
    return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t), None


TIERS6 = ("C80G", "B4G", "B4XG", "new_稳健", "new_进取", "new_放大")
