"""合约与多腿组合：到期内在价值、组合净价约定（买为正、卖为负）、最大亏损。"""
import unittest
from datetime import date

from scripts.engine.contract import Leg, OptionContract, Order, combo_payoff, max_loss

E = date(2026, 10, 16)
SHORT = OptionContract("IWM", E, 200.0, "P")
LONG = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(SHORT, -1), Leg(LONG, +1))   # put credit spread：卖 200P、买 196P


class Contract(unittest.TestCase):
    def test_put_intrinsic(self):
        self.assertEqual(SHORT.intrinsic(195.0), 5.0)
        self.assertEqual(SHORT.intrinsic(205.0), 0.0)

    def test_call_intrinsic(self):
        c = OptionContract("SPY", E, 500.0, "C")
        self.assertEqual(c.intrinsic(510.0), 10.0)
        self.assertEqual(c.intrinsic(490.0), 0.0)

    def test_defaults(self):
        self.assertEqual(SHORT.multiplier, 100)

    def test_rejects_bad_right(self):
        with self.assertRaises(ValueError):
            OptionContract("IWM", E, 200.0, "X")

    def test_hashable_key(self):
        self.assertEqual(len({SHORT, OptionContract("IWM", E, 200.0, "P")}), 1)


class Combo(unittest.TestCase):
    def test_payoff_per_combo_in_dollars(self):
        # 到期每组（×100）：现价 198 → 卖出的 200P 亏 2，买入的 196P 作废
        self.assertEqual(combo_payoff(SPREAD, 198.0), -200.0)
        self.assertEqual(combo_payoff(SPREAD, 190.0), -400.0)
        self.assertEqual(combo_payoff(SPREAD, 210.0), 0.0)

    def test_max_loss_of_credit_spread(self):
        # 收 1.10 权利金：最大亏损 = (宽 4 − 1.10) × 100
        self.assertAlmostEqual(max_loss(SPREAD, net_price=-1.10), 290.0)

    def test_max_loss_of_debit(self):
        self.assertAlmostEqual(max_loss((Leg(LONG, +1),), net_price=2.0), 200.0)

    def test_max_loss_unbounded_naked_put_is_strike(self):
        self.assertAlmostEqual(max_loss((Leg(SHORT, -1),), net_price=-3.0), (200.0 - 3.0) * 100)

    def test_order_validation(self):
        with self.assertRaises(ValueError):
            Order(SPREAD, qty=0)
        with self.assertRaises(ValueError):
            Order(SPREAD, qty=1, kind="limit")          # 限价单要给 limit
        with self.assertRaises(ValueError):
            Order(SPREAD, qty=1, kind="stop")
        o = Order(SPREAD, qty=3, kind="limit", limit=-1.05, tag="iwm_fri2")
        self.assertEqual((o.qty, o.limit, o.tag), (3, -1.05, "iwm_fri2"))


if __name__ == "__main__":
    unittest.main()
