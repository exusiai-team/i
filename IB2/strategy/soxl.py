"""SOXL 卖 put 价差（旧档）：SOXLF = sellput/spread.py 的 FINAL；SOXLCW1 = 核心仓 C + 周五一周快轮 W1（explore/soxl_timing/s09_combo.py，
RESULT 数字出自 explore/spread/l_long.py）。全部是策略细则，可以改，改了在 RESULT.md 写明。

  时点    每个交易日收盘后用 EOD 盘口决策（只用 EOD，与旧链相同）；先到期买回、再止盈、最后开新仓。
  门槛    VRP = ATM 隐含波动 − 20 日已实现波动 ≥ 档的门槛（FINAL 0.15，C / W1 0.10）；VRP 算不出（NaN）不开。
          ATM 隐含波动：当天到期最接近 7 天、行权价最接近现价的那个 put 的 IV（并列取到期短的、行权价低的）；
          已实现波动：拆股调整后收盘的最近 20 个对数收益，ddof = 1，× √252。
          拆股生效日前 guard 个日历天内（含生效日）不开：期权行权价跟着拆股调整，框架不模拟。
  到期    21 天档：18–25 天里最接近 21 天（并列取短的）；W1：只在周五开，取下一周（ISO 周）最后一个到期日。
  选腿    IV、Δ 按现货 Black-Scholes（r = 0.04，T = 自然日 / 365），从 put 中间价反解。短腿：成交量 ≥ 200、bid > 0、
          相对价差 (ask − bid) / mid ≤ 20%、行权价 < 现价，Δ 离 −0.30 不超过 tol 的里面最接近的；长腿：行权价 < 短腿、
          ask > 0、成交量 ≥ 50，Δ 最接近 −0.10。并列取行权价低的。净价按对手价（框架统一），收不到权利金不开。
  定仓    张数 = floor(min(单笔比例 × 上一交易日收盘权益, 在场上限 × 权益 − 在场最大亏损) / 每组最大亏损)；同一天 C 先、W1 后。
  出场    开仓日之后、到期日之前的收盘，按对手价平仓能赚到权利金的 tp（FINAL / C 70%、W1 50%）就整组平；不设停损。
          到期日收盘价在两行权价之间或离短腿 < 0.25% 时只买回短腿（EOD 盘口），其余框架按内在价值现金交割。
与旧链的不同：成交按对手价（旧链按中间价让 1/4 个价差）；定仓用上一交易日收盘权益（旧链用当天中间价盯市后的）；
每组最大亏损不含佣金；ATM 隐含波动的并列按上面的规则取（旧链 polars 排序不稳定，随机取）；VRP 为 NaN 不开（旧链 NaN 当作通过）。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import polars as pl

from scripts import spec
from scripts.engine.contract import Leg, OptionContract, Order, max_loss
from scripts.engine.fill import executable_net
from scripts.engine.market import SPLITS, Need, day_number, from_day_number
from scripts.plugin.base import Strategy
from scripts.plugin.greeks import implied_vol, put_delta

SYM = "SOXL"
RATE = 0.04
SHORT_D, LONG_D = 0.30, 0.10
MIN_VOL, MIN_VOL_LONG, MAX_REL = 200, 50, 0.20
DTE = (18, 21, 25)                        # 21 天档：(最短, 目标, 最长) 自然日
ATM_DTE = 7
EXPIRY_BAND = 0.0025


@dataclass(frozen=True)
class Sleeve:
    name: str
    vrp: float            # VRP 门槛
    risk: float           # 单笔最大亏损占权益
    tol: float            # 短腿 Δ 容差
    tp: float             # 止盈（赚到权利金的比例）
    weekly: bool          # True = 周五开、下周到期；False = 每天开、21 天档
    guard: int            # 拆股生效日前这么多日历天内不开


# 变体：名字 → (各仓（额度顺序）, 在场上限)
VARIANTS = {"SOXLF": ((Sleeve("FINAL", 0.15, 0.08, 0.05, 0.7, False, 25),), 0.40),
            "SOXLCW1": ((Sleeve("C", 0.10, 0.08, 0.05, 0.7, False, 25),
                         Sleeve("W1", 0.10, 0.15, 0.08, 0.5, True, 8)), 0.70)}


# ---- 纯函数（单测覆盖）----
def bs_iv(mid, S: float, K, T: float):
    """现货 Black-Scholes put 的 IV（r = RATE、无股息），区间 [0.01, 10]；等价于远期 S·e^{rT}、价格 × e^{rT} 的 Black-76。"""
    g = math.exp(RATE * T)
    with np.errstate(divide="ignore", invalid="ignore"):
        return implied_vol(np.asarray(mid, float) * g, S * g, np.asarray(K, float), T, False, lo=0.01, hi=10.0)


def put_deltas(S: float, K, T: float, iv):
    return put_delta(S * math.exp(RATE * T), K, T, iv)


def pick_expiry(t: date, exps, weekly: bool) -> date | None:
    if weekly:
        mon = t - timedelta(days=t.weekday()) + timedelta(days=7)
        c = [e for e in exps if (e - t).days >= 1 and e - timedelta(days=e.weekday()) == mon]
        return max(c, key=lambda e: (e.weekday(), e)) if c else None
    c = [e for e in exps if DTE[0] <= (e - t).days <= DTE[2]]
    return min(c, key=lambda e: (abs((e - t).days - DTE[1]), (e - t).days, e)) if c else None


def select_legs(ch: pl.DataFrame, S: float, T: float, tol: float):
    """ch：某一到期的 put（strike / bid / ask / volume）。返回 (短腿行权价, 长腿行权价) 或 None。"""
    return select_legs_cols(*(ch[x].to_numpy() for x in ("strike", "bid", "ask", "volume")), S, T, tol)


def select_legs_cols(K, b, a, vol, S: float, T: float, tol: float):
    """select_legs 的 numpy 版（回测里用，省掉小表上的 polars 调用）；按行权价稳定排序后选。"""
    o = np.argsort(K, kind="stable")
    K, b, a, vol = (np.asarray(x, float)[o] for x in (K, b, a, vol))
    mid = (b + a) / 2
    dl = put_deltas(S, K, T, bs_iv(mid, S, K, T))
    with np.errstate(divide="ignore", invalid="ignore"):
        rel = (a - b) / mid
    dev = np.abs(dl + SHORT_D)
    ok = (vol >= MIN_VOL) & (b > 0) & (rel <= MAX_REL) & (K < S) & np.isfinite(dev) & (dev <= tol)
    if not ok.any():
        return None
    Ks = K[np.flatnonzero(ok)[np.argmin(dev[ok])]]
    devl = np.abs(dl + LONG_D)
    okl = (K < Ks) & (a > 0) & (vol >= MIN_VOL_LONG) & np.isfinite(devl)
    if not okl.any():
        return None
    return float(Ks), float(K[np.flatnonzero(okl)[np.argmin(devl[okl])]])


def split_adjusted(dates, closes: np.ndarray, splits) -> np.ndarray:
    k = np.ones(len(closes))
    for d, r in splits:
        k[np.array([x < d for x in dates], dtype=bool)] *= r
    return closes / k


def realized_vol(closes: np.ndarray) -> float:
    """最近 20 个对数收益的年化波动（ddof = 1）；不够 21 个收盘为 NaN。"""
    if len(closes) < 21:
        return float("nan")
    lr = np.diff(np.log(closes[-21:]))
    return float(np.std(lr, ddof=1) * math.sqrt(252))


def iv_atm(chain: pl.DataFrame, t: date, S: float) -> float:
    return iv_atm_cols(chain["expiration"].to_physical().to_numpy(), chain["strike"].to_numpy(), (chain["right"] == "C").to_numpy(),
                       chain["bid"].to_numpy(), chain["ask"].to_numpy(), t, S)


def iv_atm_cols(exp, K, call, b, a, t: date, S: float) -> float:
    """iv_atm 的 numpy 版：put、到期 > 0 天里按 (|dte − 7|, |K/S − 1|, dte, K) 取第一个，用它中间价的 IV。"""
    dte = exp.astype(np.int64) - day_number(t)
    m = ~call & (dte > 0)
    if not m.any():
        return float("nan")
    dte, K, b, a = dte[m], K[m], b[m], a[m]
    j = np.lexsort((K, dte, np.abs(K / S - 1), np.abs(dte - ATM_DTE)))[0]
    return float(bs_iv(np.array([(b[j] + a[j]) / 2]), S, np.array([K[j]]), dte[j] / 365)[0])


def near_split(t: date, n: int, splits) -> bool:
    return any(0 <= (d - t).days <= n for d, _ in splits)


# ---- 插件 ----
class SoxlSpread(Strategy):
    def __init__(self, variant: str | None = None):
        variant = variant or next(iter(VARIANTS))
        self.name, self.params = variant, {"variant": variant}
        self.sleeves, self.inplay_cap = VARIANTS[variant]
        self.reset()

    def reset(self):
        self.meta: dict[int, Sleeve] = {}

    def needs(self):
        return {SYM: Need(eod_max_dte=45, raw_dte=45, extra=("volume",))}

    def times(self, day):
        return (spec.MARKET_CLOSE,)

    def on_time(self, bt):
        v, t = bt.view, bt.now.date()
        S = v.close(SYM, t)
        if S is None:
            return
        self._expiry(bt, S)
        self._exits(bt)
        vrp = v.cached(("soxl.vrp",), lambda: self._vrp(v, t, S))
        if not np.isfinite(vrp):
            return
        for s in self.sleeves:
            if vrp >= s.vrp and (not s.weekly or t.weekday() == 4) and not near_split(t, s.guard, SPLITS.get(SYM, ())):
                self._open(bt, s, S)

    @staticmethod
    def _vrp(v, t: date, S: float) -> float:
        h = v.history(SYM, upto=t).tail(21)
        rv = realized_vol(split_adjusted(h["date"].to_list(), h["close"].to_numpy(), SPLITS.get(SYM, ())))
        arr = v.chain_arrays(SYM)
        return float("nan") if arr is None else iv_atm_cols(*arr, t, S) - rv

    def _open(self, bt, s: Sleeve, S: float):
        v = bt.view
        pick = v.cached(("soxl.pick", s.weekly, s.tol), lambda: self._pick(v, S, s))
        if pick is None:
            return
        legs, net = pick
        risk = max_loss(legs, net)
        book = bt.book
        qty = math.floor(min(s.risk * bt.prev_equity, self.inplay_cap * book.equity() - book.inplay()) / risk + 1e-9)
        if qty < 1:
            return
        if bt.submit(Order(legs, qty, tag=s.name)) is not None:
            self.meta[max(bt.book.positions)] = s

    @staticmethod
    def _pick(v, S: float, s: Sleeve):
        """此刻按档选到期与两腿，按对手价算净价。返回 (腿, 净价) 或 None。只依赖行情，跨回测复用。"""
        t = v.today
        arr = v.chain_arrays(SYM, cols=("expiration", "strike", "right", "bid", "ask", "volume"))
        if arr is None:
            return None
        exp, K, call, b, a, vol = arr
        E = pick_expiry(t, [from_day_number(x) for x in np.unique(exp[~call])], s.weekly)
        if E is None:
            return None
        m = ~call & (exp == day_number(E))
        r = select_legs_cols(K[m], b[m], a[m], vol[m], S, (E - t).days / 365, s.tol)
        if r is None:
            return None
        legs = (Leg(OptionContract(SYM, E, r[0], "P"), -1), Leg(OptionContract(SYM, E, r[1], "P"), +1))
        bid, ask = v.quotes([x.contract for x in legs])
        net = float(executable_net(legs, bid, ask))
        if not np.isfinite(net) or net >= 0:
            return None
        return legs, net

    def _exits(self, bt):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            s = self.meta.get(pid)
            if s is None or p.expiration <= t or p.opened.date() >= t or len(p.legs) != 2:
                continue
            bid, ask = bt.view.quotes([x.contract for x in p.legs])
            cost = float(executable_net(tuple(Leg(x.contract, -x.ratio) for x in p.legs), bid, ask))
            if np.isfinite(cost) and (-p.open_net - cost) / -p.open_net >= s.tp:
                bt.close(pid, kind="tp")

    def _expiry(self, bt, S: float):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            if p.expiration != t or len(p.legs) != 2:
                continue
            short = next(x for x in p.legs if x.ratio < 0)
            long_ = next(x for x in p.legs if x.ratio > 0)
            if long_.contract.strike < S < short.contract.strike * (1 + EXPIRY_BAND):
                bt.close(pid, kind="buyback_eod", legs=(Leg(short.contract, +1),))


STRATEGY = SoxlSpread
