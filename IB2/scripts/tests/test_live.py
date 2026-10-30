"""演练出单：给定某天的权益与持仓，策略在当天各时刻下的单按真实报价列出。"""
import unittest
from datetime import datetime

from scripts import live
from scripts.tests.test_backtest import D2, SPREAD, SellOnce, market


class Plan(unittest.TestCase):
    def test_plan_one_day(self):
        orders = live.plan(SellOnce(), market(), D2, equity=25_000)
        self.assertEqual(len(orders), 1)
        o = orders[0]
        self.assertEqual((o["at"], o["action"], o["qty"], o["tag"]), (datetime(2026, 10, 13, 13, 30), "open", 2, "t"))
        self.assertAlmostEqual(o["net"], -1.05)

    def test_plan_with_existing_position_uses_room(self):
        pos = [dict(legs=SPREAD, qty=83, open_net=-1.0, tag="old")]       # 83 × 300 = 24900 在场，再开 2 × 295 超过 25000
        orders = live.plan(SellOnce(qty=2), market(), D2, equity=25_000, positions=pos)
        self.assertEqual(orders, [])


if __name__ == "__main__":
    unittest.main()
