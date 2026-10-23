"""成交规则（IB2/AGENTS.md 四"成交"）：市价按对手价；限价单提交时已可成交按对手价，之后报价触及才按限价成交；
不复制任何 slip 假设。报价是测试用的手写盘口，只检验规则，不作结论。"""
import unittest
from datetime import date, datetime

import numpy as np

from scripts.engine.contract import Leg, OptionContract, Order
from scripts.engine.fill import executable_net, fill_limit_path, fill_market

E = date(2026, 10, 16)
S = OptionContract("IWM", E, 200.0, "P")
L = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(S, -1), Leg(L, +1))
T = datetime(2026, 10, 13, 13, 30)


class Executable(unittest.TestCase):
    def test_sell_at_bid_buy_at_ask(self):
        # 卖 200P 按 bid 1.50，买 196P 按 ask 0.45 → 净价 −1.05（收 1.05）
        bid, ask = np.array([1.50, 0.40]), np.array([1.60, 0.45])
        self.assertAlmostEqual(executable_net(SPREAD, bid, ask), -1.05)

    def test_closing_reverses_sides(self):
        close = tuple(Leg(x.contract, -x.ratio) for x in SPREAD)     # 平仓：买回 200P 按 ask、卖出 196P 按 bid
        bid, ask = np.array([0.20, 0.02]), np.array([0.25, 0.05])
        self.assertAlmostEqual(executable_net(close, bid, ask), 0.23)


class Market(unittest.TestCase):
    def test_market_fill_price_fee_and_cash(self):
        f = fill_market(Order(SPREAD, qty=3), np.array([1.50, 0.40]), np.array([1.60, 0.45]), T)
        self.assertAlmostEqual(f.net, -1.05)
        self.assertAlmostEqual(f.fee, 0.65 * 2 * 3)                  # 每张每腿 0.65
        self.assertAlmostEqual(f.cash, 1.05 * 100 * 3 - 0.65 * 2 * 3)
        self.assertEqual((f.at, f.qty, f.fallback), (T, 3, False))

    def test_market_fill_flags_fallback(self):
        f = fill_market(Order(SPREAD, qty=1), np.array([1.5, 0.4]), np.array([1.6, 0.45]), T, fallback=True)
        self.assertTrue(f.fallback)

    def test_market_rejects_missing_quote(self):
        self.assertIsNone(fill_market(Order(SPREAD, qty=1), np.array([np.nan, 0.4]), np.array([1.6, 0.45]), T))
        self.assertIsNone(fill_market(Order(SPREAD, qty=1), np.array([1.5, 0.4]), np.array([1.6, 0.0]), T))


class Limit(unittest.TestCase):
    MIN = [datetime(2026, 10, 13, 13, 30 + k) for k in range(4)]

    def path(self, short_bid, long_ask):
        bid = np.array([short_bid, [0.40] * 4])
        ask = np.array([[1.70] * 4, long_ask])
        return bid, ask

    def test_marketable_on_submit_fills_at_executable(self):
        bid, ask = self.path([1.50, 1.50, 1.50, 1.50], [0.45] * 4)
        f = fill_limit_path(Order(SPREAD, qty=1, kind="limit", limit=-1.00), bid, ask, self.MIN)
        self.assertAlmostEqual(f.net, -1.05)                         # 比限价更好，按当时对手价
        self.assertEqual(f.at, self.MIN[0])

    def test_rests_then_fills_at_limit_when_touched(self):
        bid, ask = self.path([1.40, 1.45, 1.55, 1.60], [0.45] * 4)
        f = fill_limit_path(Order(SPREAD, qty=2, kind="limit", limit=-1.10), bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[2])                          # 第 3 分钟 1.55 − 0.45 = 1.10 触及
        self.assertAlmostEqual(f.net, -1.10)

    def test_never_touched_returns_none(self):
        bid, ask = self.path([1.40] * 4, [0.45] * 4)
        self.assertIsNone(fill_limit_path(Order(SPREAD, qty=1, kind="limit", limit=-1.10), bid, ask, self.MIN))

    def test_skips_minutes_without_quotes(self):
        bid, ask = self.path([np.nan, 1.60, 1.60, 1.60], [0.45] * 4)
        f = fill_limit_path(Order(SPREAD, qty=1, kind="limit", limit=-1.10), bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[1])
        self.assertAlmostEqual(f.net, -1.15)                         # 第一个有报价的分钟已可成交 → 按对手价

    def test_penetration_requires_one_tick_beyond_limit(self):
        bid, ask = self.path([1.50, 1.51, 1.52, 1.53], [0.45] * 4)
        order = Order(SPREAD, qty=1, kind="limit", limit=-1.06, confirm=(1, 1))
        f = fill_limit_path(order, bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[2])
        self.assertAlmostEqual(f.net, -1.06)
    def test_two_minute_confirmation_does_not_fill_on_first_touch(self):
        bid, ask = self.path([1.55, 1.50, 1.56, 1.57], [0.45] * 4)
        order = Order(SPREAD, qty=1, kind="limit", limit=-1.10, confirm=(0, 2))
        f = fill_limit_path(order, bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[3])
        self.assertAlmostEqual(f.net, -1.10)
    def test_two_minute_confirmation_is_broken_by_missing_quote(self):
        bid, ask = self.path([1.55, np.nan, 1.56, 1.50], [0.45] * 4)
        order = Order(SPREAD, qty=1, kind="limit", limit=-1.10, confirm=(0, 2))
        self.assertIsNone(fill_limit_path(order, bid, ask, self.MIN))
    def test_market_order_not_accepted_by_limit_path(self):
        bid, ask = self.path([1.5] * 4, [0.45] * 4)
        with self.assertRaises(ValueError):
            fill_limit_path(Order(SPREAD, qty=1), bid, ask, self.MIN)


if __name__ == "__main__":
    unittest.main()
