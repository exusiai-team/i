"""strategy/soxl.py 的策略细则：到期选择（21 天档、下周档）、选腿（Δ、流动性）、VRP 的两半（已实现波动、ATM 隐含波动）、拆股前不开。
盘口是手写的小链，只检验规则。"""
import math
import unittest
from datetime import date

import numpy as np
import polars as pl

from strategy import soxl as X

T0 = date(2026, 10, 9)                      # 周五


def bs_put(S, K, T, sig, r=X.RATE):
    d1 = (math.log(S / K) + (r + sig * sig / 2) * T) / (sig * math.sqrt(T))
    nd = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))      # noqa: E731
    return K * math.exp(-r * T) * nd(-(d1 - sig * math.sqrt(T))) - S * nd(-d1)


def chain(S=40.0, E=date(2026, 10, 30), ks=(30, 32, 34, 35, 36, 37, 38, 39, 40, 41), sig=0.9, vol=500, half=0.02):
    T = (E - T0).days / 365
    rows = []
    for k in ks:
        p = bs_put(S, k, T, sig)
        rows.append((E, float(k), "P", round(p - half, 3), round(p + half, 3), vol))
    return pl.DataFrame(rows, schema=["expiration", "strike", "right", "bid", "ask", "volume"], orient="row")


class Expiry(unittest.TestCase):
    def test_21_day_nearest_tie_shorter(self):
        exps = [date(2026, 10, 23), date(2026, 10, 28), date(2026, 11, 1), date(2026, 11, 6)]   # 14 / 19 / 23 / 28 天
        self.assertEqual(X.pick_expiry(T0, exps, weekly=False), date(2026, 10, 28))           # 19、23 并列取短的

    def test_21_day_none_in_window(self):
        self.assertIsNone(X.pick_expiry(T0, [date(2026, 10, 23), date(2026, 11, 13)], weekly=False))

    def test_weekly_last_expiry_next_week(self):
        exps = [date(2026, 10, 9), date(2026, 10, 12), date(2026, 10, 15), date(2026, 10, 16), date(2026, 10, 23)]
        self.assertEqual(X.pick_expiry(T0, exps, weekly=True), date(2026, 10, 16))
        self.assertEqual(X.pick_expiry(T0, exps[:3], weekly=True), date(2026, 10, 15))       # 节假日周：周四
        self.assertIsNone(X.pick_expiry(T0, [date(2026, 10, 23)], weekly=True))


class Legs(unittest.TestCase):
    def test_short_by_delta_long_nearest_tenth(self):
        ch = chain()
        T = 21 / 365
        r = X.select_legs(ch, 40.0, T, tol=0.05)
        self.assertIsNotNone(r)
        Ks, Kl = r
        K = ch["strike"].to_numpy()
        iv = X.bs_iv(((ch["bid"] + ch["ask"]) / 2).to_numpy(), 40.0, K, T)
        dl = X.put_deltas(40.0, K, T, iv)
        self.assertEqual(Ks, K[np.argmin(np.abs(dl + 0.30))])
        self.assertEqual(Kl, K[K < Ks][np.argmin(np.abs(dl[K < Ks] + 0.10))])

    def test_short_needs_volume(self):
        self.assertIsNone(X.select_legs(chain(vol=100), 40.0, 21 / 365, tol=0.05))

    def test_short_needs_tight_spread(self):
        self.assertIsNone(X.select_legs(chain(half=0.5), 40.0, 21 / 365, tol=0.05))

    def test_bs_iv_roundtrip(self):
        p = bs_put(40.0, 36.0, 21 / 365, 0.9)
        self.assertAlmostEqual(float(X.bs_iv(np.array([p]), 40.0, np.array([36.0]), 21 / 365)[0]), 0.9, places=6)


class Vrp(unittest.TestCase):
    def test_realized_vol_last_20_returns(self):
        c = np.exp(np.cumsum(np.r_[0.0, np.tile([0.01, -0.01], 15)]))
        lr = np.diff(np.log(c))[-20:]
        self.assertAlmostEqual(X.realized_vol(c), float(np.std(lr, ddof=1) * math.sqrt(252)))
        self.assertTrue(math.isnan(X.realized_vol(c[:20])))

    def test_split_adjust(self):
        d = [date(2021, 3, 1), date(2021, 3, 2)]
        np.testing.assert_allclose(X.split_adjusted(d, np.array([630.0, 38.5]), ((date(2021, 3, 2), 15),)), [42.0, 38.5])

    def test_iv_atm_nearest_7d_then_moneyness(self):
        a = chain(E=date(2026, 10, 16))                  # 7 天
        b = chain(E=date(2026, 10, 30), sig=2.0)         # 21 天
        iv = X.iv_atm(pl.concat([b, a]), T0, 40.2)
        p = a.filter(pl.col("strike") == 40.0)
        want = X.bs_iv(np.array([(p["bid"][0] + p["ask"][0]) / 2]), 40.2, np.array([40.0]), 7 / 365)[0]
        self.assertAlmostEqual(iv, float(want))

    def test_guard_before_split(self):
        sp = ((date(2021, 3, 2), 15),)
        self.assertTrue(X.near_split(date(2021, 2, 5), 25, sp))
        self.assertTrue(X.near_split(date(2021, 3, 2), 25, sp))
        self.assertFalse(X.near_split(date(2021, 2, 5), 8, sp))
        self.assertFalse(X.near_split(date(2021, 3, 3), 25, sp))


class Variants(unittest.TestCase):
    def test_sleeves(self):
        f = X.SoxlSpread("SOXLF")
        self.assertEqual([s.name for s in f.sleeves], ["FINAL"])
        self.assertEqual(f.inplay_cap, 0.40)
        c = X.SoxlSpread("SOXLCW1")
        self.assertEqual([s.name for s in c.sleeves], ["C", "W1"])       # 同一天 C 先占额度
        self.assertEqual(c.inplay_cap, 0.70)
        self.assertEqual(c.sleeves[1].tp, 0.5)


if __name__ == "__main__":
    unittest.main()
