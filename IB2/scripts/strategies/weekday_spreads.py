"""IWM / SPY 按星期几的 put 价差组合（VS15 族：R / I / L / E / V / VS / VSC / VC 各档），从 sellput/explore/opt/strategy.py 迁来。
全部是策略细则，可以改，改了在 RESULT.md 写明。

一条流 = 标的 × 开仓星期几 × 到期（开仓后第 h 个交易日）× 短腿 |Δ| × 宽度（长腿 = 短腿行权价 − 宽度 × 远期）× 出场。
  开仓    IWM 流 13:30、SPY 流 15:50，用该分钟的链（截至该分钟的最后有效报价）选腿、市价成交；那天没有分钟报价就改到收盘用 EOD 盘口开。
          IWM 周一 / 周三到期 2021-10、周二到期 2024-04 才挂牌，此前 (wd, h) ∈ FILL_SLOTS 的流改开同参数的 RUTW（收盘、EOD）。
  门槛    VIX ≤ 30；周五开的流另要 VIX / VIX3M < 1；持有 ≥ 2 天的流持有期 (开仓日, 到期日] 内没有 FOMC 决议日；
          中间夹休市的长间隔不做（到期日跨度 > normal_gap）。盘中开仓用前一交易日收盘值，收盘开仓用当天收盘值。
  定仓    张数 = floor(比例 × 波动倍数 × 上一交易日收盘权益 / 每组最大亏损)，再受两道上限：
          在场亏损（框架的 MAX_INPLAY）与尾部预算（周一、周四、周五开仓时，TAIL_SCEN 每个同跌情景下
          在场仓位 + 今天已开 + 本单的到期内在价值 ≥ −上限 × 权益；不计当天到期的仓位）。
          同一天的额度顺序 = 开仓时刻先后，同一时刻按档位列出的顺序。
  出场    持有 ≥ 2 天的流：开仓日之后、到期日之前的收盘，平仓成本 ≥ (1 + stop) × 权利金就整组平；有 tp 的流赚到 tp 比例就平。
          到期日 15:50：远期在两行权价之间或离短腿 < 0.25% 时只买回短腿（避免实物交割；没有分钟报价时改到收盘按收盘价判断）；
          RUTW 现金交割，不买回。其余持有到期，框架按内在价值现金交割。"""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import polars as pl

from scripts import spec
from scripts.engine.contract import Leg, OptionContract, Order, combo_payoff, max_loss
from scripts.engine.fill import executable_net
from scripts.engine.market import Need
from scripts.strategies.base import Strategy
from scripts.strategies.greeks import black76, implied_vol, parity_forward, put_delta  # noqa: F401  (black76 供测试)


@dataclass(frozen=True)
class Stream:
    name: str
    sym: str
    weekday: int          # 0 = 周一 … 4 = 周五
    h: int                # 到期 = 开仓后第 h 个交易日
    delta: float          # 短腿 |Δ|
    width: float          # 长腿 = 短腿行权价 − width × F
    tp: float | None      # 止盈（赚到权利金的比例）
    stop: float | None    # 收盘停损（亏损 ≥ stop × 权利金）


def _s(name, sym, wd, h, d, w, tp=None, stop=2.0):
    return name, Stream(name, sym, wd, h, d, w, tp, stop)


STREAMS = dict([
    _s("iwm_fri1_d25_w20", "IWM", 4, 1, 0.25, 0.20), _s("iwm_mon1_d25_w8", "IWM", 0, 1, 0.25, 0.08),
    _s("spy_thu6_d20_w16", "SPY", 3, 6, 0.20, 0.16, 0.3), _s("iwm_fri2_d20_w2", "IWM", 4, 2, 0.20, 0.02),
    _s("spy_fri5_d20_w8", "SPY", 4, 5, 0.20, 0.08, 0.3), _s("iwm_mon2_d10_w8", "IWM", 0, 2, 0.10, 0.08),
    _s("iwm_fri2_d25_w2", "IWM", 4, 2, 0.25, 0.02), _s("spy_thu6_d40_w16", "SPY", 3, 6, 0.40, 0.16, 0.3),
    _s("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02), _s("iwm_fri1_d5_w2", "IWM", 4, 1, 0.05, 0.02),
    _s("iwm_mon1_d25_w2", "IWM", 0, 1, 0.25, 0.02), _s("iwm_mon2_d10_w20", "IWM", 0, 2, 0.10, 0.20),
    _s("iwm_mon2_d5_w20", "IWM", 0, 2, 0.05, 0.20), _s("iwm_mon2_d5_w8", "IWM", 0, 2, 0.05, 0.08),
    _s("spy_fri1_d40_w16", "SPY", 4, 1, 0.40, 0.16), _s("spy_fri1_d5_w2", "SPY", 4, 1, 0.05, 0.02),
    _s("spy_thu6_d15_w16", "SPY", 3, 6, 0.15, 0.16, 0.3)])

# 尾部情景 (IWM 跌幅, SPY 跌幅)：同跌 2%–12%、IWM / SPY 分开跌，加 1990 年以来会开仓的窗口里最坏的 5 组真实联合跌幅
TAIL_SCEN = ((0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.10, 0.10), (0.12, 0.12),
             (0.02, 0.01), (0.04, 0.02), (0.06, 0.03), (0.01, 0.03),
             (0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))
TAIL_WEEKDAYS = (0, 3, 4)


def cap_table(c: float, scen=TAIL_SCEN) -> tuple:
    """分级上限：c × min(1, sqrt(max(IWM 跌幅, SPY 跌幅) / 12%))。"""
    return tuple(c * min(1.0, (max(a, b) / 0.12) ** 0.5) for a, b in scen)


@dataclass(frozen=True)
class Tier:
    weights: dict                         # 流名 → 单笔比例（额度顺序 = 列出顺序）
    cap_c: float                          # 尾部上限 c
    vol: tuple | None = None              # (τ, 下限, 上限)：按 IWM / SPY 20 日已实现波动反向定仓
    cap_vol: tuple | None = None          # (thr, hi)：平静时放宽跌幅 ≤ thr 的情景上限


def _x(w: dict, k: float) -> dict:
    return {n: round(min(1.0, rf * k), 4) for n, rf in w.items()}


_R1 = {"iwm_fri1_d25_w20": 0.39, "iwm_mon1_d25_w8": 0.43, "spy_thu6_d20_w16": 0.77, "iwm_fri2_d20_w2": 0.19}
_I1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.40, "iwm_mon2_d10_w8": 0.44, "spy_thu6_d20_w16": 0.70, "iwm_fri2_d25_w2": 0.29}
_L1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.20, "iwm_mon2_d10_w8": 0.50, "spy_thu6_d40_w16": 0.24, "iwm_fri2_d25_w2": 0.26}
_VS1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.22, "iwm_mon2_d10_w8": 0.13, "spy_thu6_d40_w16": 0.21,
        "iwm_fri2_d25_w2": 0.26, "spy_fri2_d15_w2": 0.19}
_E1 = {"iwm_fri1_d25_w20": 0.4475, "iwm_fri1_d5_w2": 0.0258, "iwm_fri2_d20_w2": 0.0158, "iwm_fri2_d25_w2": 0.0775,
       "iwm_mon1_d25_w2": 0.0367, "iwm_mon1_d25_w8": 0.0858, "iwm_mon2_d10_w20": 0.0833, "iwm_mon2_d10_w8": 0.0783,
       "iwm_mon2_d5_w20": 0.0833, "iwm_mon2_d5_w8": 0.2833, "spy_fri1_d40_w16": 0.0442, "spy_fri1_d5_w2": 0.0892,
       "spy_fri5_d20_w8": 0.1533, "spy_thu6_d15_w16": 0.1483, "spy_thu6_d20_w16": 0.5042, "spy_thu6_d40_w16": 0.0633}
_VOL = (0.1763, 0.5, 1.5)
TIERS = {"R1": Tier(_R1, 0.35), "R15": Tier(_x(_R1, 1.5), 0.50), "R2": Tier(_x(_R1, 2.0), 0.65),
         "I1": Tier(_I1, 0.35), "I15": Tier(_x(_I1, 1.5), 0.50), "I2": Tier(_x(_I1, 2.0), 0.65),
         "L1": Tier(_L1, 0.35), "L15": Tier(_x(_L1, 1.5), 0.50), "L2": Tier(_x(_L1, 2.0), 0.65),
         "E1": Tier(_E1, 0.35),
         "V1": Tier(_L1, 0.35, _VOL), "V15": Tier(_x(_L1, 1.5), 0.50, _VOL), "V2": Tier(_x(_L1, 2.0), 0.65, _VOL),
         "VS1": Tier(_VS1, 0.35, _VOL), "VS15": Tier(_x(_VS1, 1.5), 0.50, _VOL),
         "VSC15": Tier(_x(_VS1, 1.5), 0.50, _VOL, (0.047, 1.25)), "VC2": Tier(_x(_L1, 2.0), 0.65, _VOL, (0.08, 1.5))}
DEFAULT_TIER = "VS15"

ENTRY = {"IWM": time(13, 30), "SPY": time(15, 50)}
EXPIRY_CHECK = time(15, 50)
EXPIRY_BAND = 0.0025
VIX_MAX, TS_MAX = 30.0, 1.0
FILL_SLOTS = {(4, 1), (0, 1), (0, 2), (4, 2)}
LISTED = {0: date(2021, 10, 18), 1: date(2024, 4, 23), 2: date(2021, 10, 13)}     # IWM 各到期星期几的周度期权挂牌日
INDEX_FOR = {"IWM": "RUTW"}
CASH_INDEX = {"RUTW": "^RUT"}
FOMC = frozenset(date.fromisoformat(d) for d in (
    "2020-01-29 2020-03-18 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16 2021-01-27 2021-03-17 "
    "2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15 2022-01-26 2022-03-16 2022-05-04 2022-06-15 "
    "2022-07-27 2022-09-21 2022-11-02 2022-12-14 2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 "
    "2023-11-01 2023-12-13 2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18 "
    "2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 2026-01-28 2026-03-18 "
    "2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09 2027-01-27 2027-03-17 2027-04-28 2027-06-09 "
    "2027-07-28 2027-09-15 2027-10-27 2027-12-08").split())


# ---- 纯函数（单测覆盖）----
def normal_gap(weekday: int, h: int) -> int:
    """h 个交易日正常对应的日历天数；实际跨度更长 = 中间有休市，不开。"""
    return h + 2 * ((weekday + h) // 5)


def gate_ok(s: Stream, t0: date, E: date, vix: float | None, vix3m: float | None) -> bool:
    if vix is None or vix > VIX_MAX:
        return False
    if s.weekday == 4 and not (vix3m is not None and vix3m > 0 and vix / vix3m < TS_MAX):
        return False
    if s.h >= 2 and any(t0 < d <= E for d in FOMC):
        return False
    return True


def vol_mult(tier: Tier, rv: float | None) -> float:
    if tier.vol is None:
        return 1.0
    tau, lo, hi = tier.vol
    return min(max(tau / rv, lo), hi)


def _expiry_cols(ch: pl.DataFrame, E: date):
    """链里到期 E 的几列转成 numpy（行序不变）：行权价、是否 call、bid、ask。之后的计算都在 numpy 上做，
    避免在几百行的小表上反复 filter / sort / pivot（每次 polars 调用有约 0.1 ms 的固定开销，回测里要调几万次）。"""
    c = ch.filter(pl.col("expiration") == E)
    return c["strike"].to_numpy(), (c["right"] == "C").to_numpy(), c["bid"].to_numpy(), c["ask"].to_numpy()


def forward(ch: pl.DataFrame, E: date, df: float) -> float:
    """链里到期 E 的平价远期（两边都要有效双边报价）。"""
    return _forward(*_expiry_cols(ch, E), df)


def _forward(K, call, b, a, df: float) -> float:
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


def select_spread(ch: pl.DataFrame, E: date, delta: float, width: float, T: float, df: float, sym: str = "IWM"):
    """在链 ch（某一时刻、含 call 与 put）里为到期 E 选 put 价差：短腿 Δ 最接近 −delta（要 bid > 0），
    长腿 = 不高于 短腿 − width × F 的最高行权价。返回 ((短腿, 长腿), F) 或 None。"""
    K, call, b, a = _expiry_cols(ch, E)
    F = _forward(K, call, b, a, df)
    if not np.isfinite(F):
        return None
    o = np.argsort(K[~call], kind="stable")                   # put 按行权价排
    K, b, a = K[~call][o], b[~call][o], a[~call][o]
    good = (b > 0) & (a > b)
    iv = np.full(len(K), np.nan)
    if good.any():
        iv[good] = implied_vol(((b + a) / 2)[good] / df, F, K[good], T, False)
    dl = put_delta(F, K, T, iv)
    cand = np.isfinite(dl) & (b > 0)
    if not cand.any():
        return None
    j = np.flatnonzero(cand)[np.argmin(np.abs(dl[cand] + delta))]
    Ks = float(K[j])
    lower = K[K <= Ks - width * F + 1e-9]
    if not len(lower) or lower.max() >= Ks:
        return None
    return legs_of(sym, E, Ks, float(lower.max())), F


def legs_of(sym: str, E: date, Ks: float, Kl: float):
    return (Leg(OptionContract(sym, E, Ks, "P"), -1), Leg(OptionContract(sym, E, Kl, "P"), +1))


def tail_qty(legs, spots: dict, book, scen, caps, equity: float) -> int | None:
    """尾部预算允许的最多组数（None = 不受限）。book = [(腿, 组数)]；spots = 标的 → 参考价。"""
    out = None
    for (di, ds), c in zip(scen, caps):
        sh = {u: px * (1 - (ds if u in ("SPY", "SPXW") else di)) for u, px in spots.items()}
        pay = combo_payoff(legs, sh[legs[0].contract.underlying])
        if pay >= 0:
            continue
        have = sum(q * combo_payoff(lg, sh[lg[0].contract.underlying]) for lg, q in book)
        n = math.floor((c * equity + have) / -pay + 1e-9)
        out = n if out is None else min(out, n)
    return None if out is None else max(out, 0)


def exit_signal(credit: float, cost: float, tp: float | None, stop: float | None) -> str | None:
    gain = (credit - cost) / credit
    if tp is not None and gain >= tp:
        return "tp"
    if stop is not None and gain <= -stop:
        return "stop"
    return None


def needs_buyback(Ks: float, Kl: float, F: float) -> bool:
    return Kl < F < Ks * (1 + EXPIRY_BAND)


# ---- 插件 ----
class WeekdaySpreads(Strategy):
    def __init__(self, tier: str = DEFAULT_TIER):
        self.tier_name, self.tier = tier, TIERS[tier]
        self.name = f"weekday_spreads:{tier}"
        self.params = {"tier": tier}
        self.streams = [STREAMS[n] for n in self.tier.weights]
        self.reset()

    def reset(self):
        self.meta: dict[int, tuple] = {}         # 持仓 id → (流, 标的)
        self.deferred: list = []
        self._checked: set = set()               # 当天 15:50 已用分钟报价判断过到期买回的持仓
        self._day = None
        self._calendar = None

    def needs(self):
        m = (ENTRY["IWM"], ENTRY["SPY"])
        return {"IWM": Need(14, m), "SPY": Need(14, m), "RUTW": Need(10, ())}

    def tickers(self):
        return ("^VIX", "^VIX3M", "^IRX", "^RUT", "IWM", "SPY")

    def times(self, day):
        return (ENTRY["IWM"], ENTRY["SPY"], spec.MARKET_CLOSE)

    # ---- 当天的公共量 ----
    def _start_day(self, bt):
        v, t = bt.view, bt.now.date()
        self._day, self.deferred, self._checked = t, [], set()
        if self._calendar is None:
            self._calendar = v.calendar()                        # 休市安排事先公布，整段取一次
        cal = self._calendar
        self._i = bisect_left(cal, t)
        self._prev = cal[self._i - 1] if self._i > 0 else None
        self._rv = v.cached(("weekday_spreads.rv",), lambda: self._realized_vol(v, t)) if self.tier.vol is not None else None
        self._mult = vol_mult(self.tier, self._rv)
        self._caps = cap_table(self.tier.cap_c)
        if self.tier.cap_vol is not None:
            thr, hi = self.tier.cap_vol
            g = min(max(self.tier.vol[0] / self._rv, 1.0), hi)
            self._caps = tuple(c * (g if max(a, b) <= thr + 1e-9 else 1.0) for c, (a, b) in zip(self._caps, TAIL_SCEN))

    @staticmethod
    def _realized_vol(v, t: date) -> float:
        """IWM、SPY 截至前一交易日的 20 日已实现波动（年化）的平均。"""
        lr = []
        for u in ("IWM", "SPY"):
            c = v.history(u, upto=t - timedelta(days=1))["close"].to_numpy()[-21:]     # date < t
            x = np.diff(np.log(c))
            lr.append(float(np.sqrt(np.var(x, ddof=1) * 252)))
        return sum(lr) / len(lr)

    @staticmethod
    def _rate(v, day) -> float:
        """day 及以前最后一个 ^IRX 收盘（年化）。"""
        def f():
            h = v.history("^IRX", upto=day)
            return float(h["close"][-1]) / 100 if h.height else 0.04
        return v.cached(("weekday_spreads.rate", day), f)

    def _E(self, s: Stream):
        cal, i = self._calendar, self._i
        if len(cal) <= i + s.h:
            return None
        E = cal[i + s.h]
        return E if (E - cal[i]).days <= normal_gap(s.weekday, s.h) else None

    def _spots(self, bt, at: time | None) -> dict:
        """尾部情景的参考价：盘中用该分钟最近到期的平价远期，收盘用当天收盘价；RUTW 用 ^RUT 按 IWM 同比例换算。
        只依赖行情，同一时刻的几条流、几次回测共用一份。"""
        return bt.view.cached(("weekday_spreads.spots", at), lambda: self._spots_at(bt, at))

    def _spots_at(self, bt, at: time | None) -> dict:
        v, t = bt.view, bt.now.date()
        out = {}
        for u in ("IWM", "SPY"):
            px = None
            if at is not None:
                ch = v.minute_chain(u, at)
                if ch is not None and not ch.is_empty():
                    e0 = ch["expiration"].min()
                    T = max((datetime.combine(e0, spec.MARKET_CLOSE) - bt.now).total_seconds(), 60) / 86400 / 365
                    px = forward(ch, e0, math.exp(-self._rate(v, self._prev or t) * T))
                    px = px if np.isfinite(px) else None
            if px is None:
                day = t if at is None else self._prev
                px = v.close(u, day) if day else None
            out[u] = px
        prev = self._prev
        rut, iwm = (v.close("^RUT", prev), v.close("IWM", prev)) if prev else (None, None)
        if rut and iwm and out.get("IWM"):
            out["RUTW"] = rut * out["IWM"] / iwm
        return out

    def _book(self, today: date):
        return [(p.legs, p.qty) for p in self._bt.book.positions.values() if p.expiration > today]

    # ---- 回调 ----
    def on_time(self, bt):
        self._bt = bt
        t, at = bt.now.date(), bt.now.time()
        if self._day != t:
            self._start_day(bt)
        if at == EXPIRY_CHECK:
            self._expiry(bt, minute=True)
        if at in (ENTRY["IWM"], ENTRY["SPY"]):
            for s in self.streams:
                if s.weekday == t.weekday() and ENTRY[s.sym] == at:
                    self._open(bt, s, at)
        if at == spec.MARKET_CLOSE:
            self._expiry(bt, minute=False)
            for s, sym in self.deferred:
                self._open(bt, s, None, sym)
            self._exits(bt)

    def _open(self, bt, s: Stream, at: time | None, sym: str | None = None):
        v, t = bt.view, bt.now.date()
        E = self._E(s)
        if E is None:
            return
        sym = sym or s.sym
        if sym == "IWM" and E < LISTED.get(E.weekday(), date.min) and (s.weekday, s.h) in FILL_SLOTS:
            sym = INDEX_FOR["IWM"]
            if at is not None:
                self.deferred.append((s, sym))
                return
        gday = self._prev if at is not None else t
        if gday is None or not gate_ok(s, t, E, v.close("^VIX", gday), v.close("^VIX3M", gday)):
            return
        # 选腿只依赖此刻的行情与流的参数（不依赖权益、持仓），按 (标的, 到期, Δ, 宽度) 跨回测复用
        pick = v.cached(("weekday_spreads.pick", sym, E, s.delta, s.width, gday),
                        lambda: self._pick(v, sym, E, s.delta, s.width, at, gday))
        if pick == "defer":
            self.deferred.append((s, sym))               # 当天没有分钟报价：改到收盘用 EOD 盘口
            return
        if pick is None:
            return
        legs, net = pick
        risk = max_loss(legs, net)
        rf = self.tier.weights[s.name]
        qty = math.floor(rf * self._mult * bt.prev_equity / risk + 1e-9)
        book = bt.book
        qty = min(qty, math.floor((spec.MAX_INPLAY * book.equity() - book.inplay()) / risk + 1e-9))
        if t.weekday() in TAIL_WEEKDAYS:
            spots = self._spots(bt, at)
            if any(spots.get(u) is None for u in ("IWM", "SPY")) or (sym == "RUTW" and "RUTW" not in spots):
                return
            cap = tail_qty(legs, spots, self._book(t), TAIL_SCEN, self._caps, bt.prev_equity)
            if cap is not None:
                qty = min(qty, cap)
        if qty < 1:
            return
        f = bt.submit(Order(legs, qty, tag=s.name if sym == s.sym else f"{s.name}~{sym.lower()}"))
        if f is not None:
            pid = max(bt.book.positions)
            self.meta[pid] = (s, sym)

    def _pick(self, v, sym: str, E: date, delta: float, width: float, at: time | None, gday: date):
        """此刻为到期 E 选 put 价差并按对手价算净价。返回 (腿, 净价)；"defer" = 盘中没有该到期的分钟报价；None = 不开。"""
        if at is not None:
            ch = v.minute_chain(sym, at)
            q = ch.filter(pl.col("expiration") == E) if ch is not None else None
            if q is None or q.is_empty():
                return "defer"
            T = max((datetime.combine(E, spec.MARKET_CLOSE) - v.now).total_seconds(), 60) / 86400 / 365
        else:
            q = v.eod_chain(sym).filter(pl.col("expiration") == E)
            T = max((E - v.today).days, 0.5) / 365
        df = math.exp(-self._rate(v, gday) * T)
        r = select_spread(q, E, delta, width, T, df, sym=sym)          # 只传到期 E 的那段链，下游少过滤整条链
        if r is None:
            return None
        legs, F = r
        idx = {(k, x): (b, a) for k, x, b, a in q.select("strike", "right", "bid", "ask").iter_rows()}
        bid = np.array([idx.get((x.contract.strike, "P"), (np.nan, np.nan))[0] for x in legs])
        ask = np.array([idx.get((x.contract.strike, "P"), (np.nan, np.nan))[1] for x in legs])
        net = float(executable_net(legs, bid, ask))
        if not np.isfinite(net) or net >= 0:
            return None
        return legs, net

    def _exits(self, bt):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            s, sym = self.meta.get(pid, (None, None))
            if s is None or p.expiration <= t or p.opened.date() >= t or len(p.legs) != 2:
                continue
            bid, ask = bt.view.quotes([x.contract for x in p.legs])
            cost = float(executable_net(tuple(Leg(x.contract, -x.ratio) for x in p.legs), bid, ask))
            if not np.isfinite(cost):
                continue
            why = exit_signal(-p.open_net, cost, s.tp, s.stop)
            if why:
                bt.close(pid, kind=why)

    @staticmethod
    def _expiry_forward(v, u: str) -> float | None:
        """到期日 15:50 当天到期那组的平价远期；没有分钟报价或算不出为 None。"""
        ch = v.minute_chain(u, EXPIRY_CHECK)
        if ch is None or ch.is_empty():
            return None
        F = forward(ch, v.today, 1.0)
        return F if np.isfinite(F) else None

    def _expiry(self, bt, minute: bool):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            if p.expiration != t or len(p.legs) != 2 or (not minute and pid in self._checked):
                continue
            short = next(x for x in p.legs if x.ratio < 0)
            long_ = next(x for x in p.legs if x.ratio > 0)
            u = short.contract.underlying
            if u in CASH_INDEX:
                continue
            if minute:
                F = bt.view.cached(("weekday_spreads.expiry_fwd", u), lambda: self._expiry_forward(bt.view, u))
                if F is None:
                    continue
                self._checked.add(pid)
            else:
                F = bt.view.close(u, t)
                if F is None:
                    continue
            if needs_buyback(short.contract.strike, long_.contract.strike, F):
                bt.close(pid, kind="buyback" if minute else "buyback_eod", legs=(Leg(short.contract, +1),))
