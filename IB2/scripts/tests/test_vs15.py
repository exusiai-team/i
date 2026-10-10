"""strategy/vs15.py 的策略细则：选腿、尾部预算定仓、止盈止损、到期买回、门槛、交易日推算。
盘口是手写的小链，只检验规则。"""
import unittest
from datetime import date, time

import numpy as np
import polars as pl

from scripts.engine.contract import Leg, OptionContract
from scripts.plugin.greeks import black76
from strategy import vs15 as W

E = date(2026, 10, 16)


def chain(F=200.0, ks=(190.0, 192.0, 194.0, 196.0, 198.0, 200.0, 202.0), T=3 / 365, sig=0.2):
    rows = []
    for k in ks:
        p = float(black76(F, k, T, sig, False))
        c = float(black76(F, k, T, sig, True))
        rows += [(E, k, "P", round(p - 0.02, 2), round(p + 0.02, 2)), (E, k, "C", round(c - 0.02, 2), round(c + 0.02, 2))]
    return pl.DataFrame(rows, schema=["expiration", "strike", "right", "bid", "ask"], orient="row")


class Select(unittest.TestCase):
    def test_short_by_delta_long_below_width(self):
        legs, F = W.select_spread(chain(), E, delta=0.25, width=0.02, T=3 / 365, df=1.0)
        self.assertAlmostEqual(F, 200.0, delta=0.05)
        s, l = legs
        self.assertEqual((s.ratio, l.ratio), (-1, +1))
        self.assertEqual(s.contract.strike, 198.0)        # 3 天 20% 波动下 198P 的 Δ 最接近 −0.25
        self.assertEqual(l.contract.strike, 194.0)        # 198 − 2% × 200 = 194

    def test_no_expiry_returns_none(self):
        self.assertIsNone(W.select_spread(chain(), date(2026, 10, 23), 0.25, 0.02, 3 / 365, 1.0))

    def test_no_lower_strike_returns_none(self):
        self.assertIsNone(W.select_spread(chain(ks=(198.0, 200.0, 202.0)), E, 0.25, 0.20, 3 / 365, 1.0))


S = OptionContract("IWM", E, 200.0, "P")
L = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(S, -1), Leg(L, +1))


class Tail(unittest.TestCase):
    def test_budget_caps_qty(self):
        # 同跌 3%：现价 200 → 194，每组亏 400；上限 c = 0.5 × sqrt(3/12) = 0.25 × 权益 10000 = 2500 → 最多 6 组
        q = W.tail_qty(SPREAD, {"IWM": 200.0, "SPY": 500.0}, book=[], scen=((0.03, 0.03),), caps=(0.25,), equity=10_000)
        self.assertEqual(q, 6)

    def test_existing_book_uses_budget(self):
        q = W.tail_qty(SPREAD, {"IWM": 200.0, "SPY": 500.0}, book=[(SPREAD, 3)], scen=((0.03, 0.03),), caps=(0.25,),
                       equity=10_000)
        self.assertEqual(q, 3)

    def test_unbounded_when_no_loss(self):
        q = W.tail_qty(SPREAD, {"IWM": 210.0, "SPY": 500.0}, book=[], scen=((0.01, 0.01),), caps=(0.1,), equity=10_000)
        self.assertIsNone(q)

    def test_cap_table(self):
        caps = W.cap_table(0.50, ((0.03, 0.03), (0.12, 0.10), (0.20, 0.01)))
        np.testing.assert_allclose(caps, (0.25, 0.5, 0.5))


class Exits(unittest.TestCase):
    def test_take_profit_and_stop(self):
        # 收 1.00：平仓成本 0.60 → 赚 40% ≥ 30%；成本 3.10 → 亏 2.1 倍 ≥ 2 倍
        self.assertEqual(W.exit_signal(credit=1.0, cost=0.60, tp=0.3, stop=2.0), "tp")
        self.assertEqual(W.exit_signal(credit=1.0, cost=3.10, tp=0.3, stop=2.0), "stop")
        self.assertIsNone(W.exit_signal(credit=1.0, cost=1.50, tp=0.3, stop=2.0))
        self.assertIsNone(W.exit_signal(credit=1.0, cost=0.10, tp=None, stop=2.0))

    def test_buyback_band(self):
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=199.0))
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.4))      # 短腿上方 0.25% 内
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.6))
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=195.0))     # 两腿都价内：任其交割


class Gates(unittest.TestCase):
    def test_vix_ts_fomc(self):
        fri = next(s for s in W.STREAMS if s.name == "iwm_fri2_d25_w2")
        self.assertTrue(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=20, vix3m=22))
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=31, vix3m=35))
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=22, vix3m=21))   # 倒挂
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 14), date(2025, 3, 19), vix=15, vix3m=20))  # 持有期含 FOMC 03-19
        mon1 = next(s for s in W.STREAMS if s.name == "iwm_mon1_d25_w8")
        self.assertTrue(W.gate_ok(mon1, date(2025, 3, 17), date(2025, 3, 18), vix=15, vix3m=None))  # 1 天流不查 FOMC / 期限结构

    def test_normal_gap(self):
        self.assertEqual(W.normal_gap(4, 1), 3)
        self.assertEqual(W.normal_gap(4, 2), 4)
        self.assertEqual(W.normal_gap(3, 6), 8)

    def test_variants(self):
        w = W.weights("VS15")
        self.assertEqual(list(w), ["spy_fri5_d20_w8", "iwm_mon1_d25_w8", "iwm_mon2_d10_w8",
                                   "spy_thu6_d40_w16", "iwm_fri2_d25_w2", "spy_fri2_d15_w2"])
        self.assertAlmostEqual(w["iwm_fri2_d25_w2"], 0.39)
        self.assertAlmostEqual(W.weights("VS1")["iwm_fri2_d25_w2"], 0.26)
        self.assertEqual(W.VS15("VS15").caps, W.cap_table(0.50))
        self.assertEqual(W.VS15("VS1").caps, W.cap_table(0.35))
        self.assertEqual(len(W.TAIL_SCEN), 16)
        self.assertAlmostEqual(W.vol_mult(0.1763 / 2), 1.5)
        self.assertAlmostEqual(W.vol_mult(0.1763 * 4), 0.5)

if __name__ == "__main__":
    unittest.main()
