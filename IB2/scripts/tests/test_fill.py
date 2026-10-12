"""成交规则（IB2/AGENTS.md 四"成交"）：市价按对手价；限价单提交时已可成交按对手价，之后报价触及才按限价成交；
不复制任何 slip 假设。报价是测试用的手写盘口，只检验规则，不作结论。"""
import unittest
from datetime import date, datetime

import numpy as np

from scripts.engine.contract import Leg, OptionContract, Order
from scripts.engine.fill import executable_net, fill_limit_path, fill_market, fill_stop_path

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


class Stop(unittest.TestCase):
    """条件平仓单（#41 记录 63）：组合净价（买为正）的触发价 ≥ limit 就在那一分钟按对手价成交；trigger 选按对手价或中间价判断。"""
    MIN = [datetime(2026, 10, 13, 10, k) for k in range(4)]
    CLOSE = tuple(Leg(x.contract, -x.ratio) for x in SPREAD)          # 买回 200P、卖出 196P

    def path(self, short_bid, short_ask, long_bid=(0.40,) * 4, long_ask=(0.45,) * 4):
        return np.array([short_bid, long_bid], float), np.array([short_ask, long_ask], float)

    def test_triggers_on_executable_and_fills_there(self):
        # 对手价 = 短腿 ask − 长腿 bid：0.90、1.10、1.30、1.50；触发价 1.20 → 第 3 分钟按 1.30 成交（不是按触发价）
        bid, ask = self.path([0.85, 1.05, 1.25, 1.45], [0.90 + 0.40, 1.10 + 0.40, 1.30 + 0.40, 1.50 + 0.40])
        f = fill_stop_path(Order(self.CLOSE, qty=2, kind="stop", limit=1.20), bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[2])
        self.assertAlmostEqual(f.net, 1.30)
        self.assertAlmostEqual(f.fee, 0.65 * 2 * 2)

    def test_mid_trigger_ignores_wide_ask(self):
        # 第 2 分钟短腿 ask 跳到 2.0（对手价 1.60 ≥ 1.20），中间价 (0.80 + 2.00)/2 − 0.425 = 0.975 不到 → 不触发；
        # 第 4 分钟中间价 (1.20 + 1.40)/2 − 0.425 = 0.875 … 都不到 → 只有第 3 分钟 (1.6 + 1.8)/2 − 0.425 = 1.275 触发
        bid, ask = self.path([0.70, 0.80, 1.60, 1.20], [0.80, 2.00, 1.80, 1.40])
        f = fill_stop_path(Order(self.CLOSE, qty=1, kind="stop", limit=1.20, trigger="mid"), bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[2])
        self.assertAlmostEqual(f.net, 1.80 - 0.40)
        g = fill_stop_path(Order(self.CLOSE, qty=1, kind="stop", limit=1.20), bid, ask, self.MIN)
        self.assertEqual(g.at, self.MIN[1])                          # 按对手价判断就在第 2 分钟被扫出去

    def test_never_triggered_returns_none(self):
        bid, ask = self.path([0.5] * 4, [0.6] * 4)
        self.assertIsNone(fill_stop_path(Order(self.CLOSE, qty=1, kind="stop", limit=1.20), bid, ask, self.MIN))

    def test_trigger_minute_without_executable_rolls_to_next_quote(self):
        # 第 2 分钟中间价触发，但长腿 bid 缺（对手价不可成交）→ 顺延到第 3 分钟按对手价成交
        bid, ask = self.path([1.50, 1.50, 1.50, 1.50], [1.60] * 4, long_bid=(0.40, 0.0, 0.40, 0.40), long_ask=(0.45, 0.05, 0.45, 0.45))
        bid[0, 0], ask[0, 0] = 0.5, 0.6
        f = fill_stop_path(Order(self.CLOSE, qty=1, kind="stop", limit=1.00, trigger="mid"), bid, ask, self.MIN)
        self.assertEqual(f.at, self.MIN[2])
        self.assertAlmostEqual(f.net, 1.60 - 0.40)

    def test_order_validation(self):
        with self.assertRaises(ValueError):
            Order(self.CLOSE, qty=1, kind="stop")                    # 要触发价
        with self.assertRaises(ValueError):
            Order(self.CLOSE, qty=1, kind="stop", limit=1.0, trigger="last")
        with self.assertRaises(ValueError):
            fill_stop_path(Order(self.CLOSE, qty=1, kind="limit", limit=1.0), *self.path([1] * 4, [1] * 4), self.MIN)


if __name__ == "__main__":
    unittest.main()
