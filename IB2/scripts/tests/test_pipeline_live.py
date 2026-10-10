"""流水线：输出缺失或旧于输入才重跑。演练出单：给定某天的权益与持仓，策略在当天各时刻下的单按真实报价列出。"""
import os
import tempfile
import time as _t
import unittest
from datetime import date, datetime, time
from pathlib import Path

from scripts.engine.contract import Leg
from scripts import live, pipeline
from scripts.tests.test_backtest import D2, SPREAD, SellOnce, market


class Steps(unittest.TestCase):
    def test_runs_only_when_stale(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "in.txt", Path(d) / "out.txt"
            src.write_text("a")
            calls = []
            step = pipeline.Step("copy", lambda: [src], lambda: [out], lambda: (calls.append(1), out.write_text(src.read_text())))
            self.assertEqual(pipeline.run([step])[0][1], "built")
            self.assertEqual(pipeline.run([step])[0][1], "fresh")
            _t.sleep(0.02)
            src.write_text("b")
            os.utime(src, None)
            self.assertEqual(pipeline.run([step])[0][1], "built")
            self.assertEqual(len(calls), 2)
            self.assertEqual(pipeline.run([step], force=True)[0][1], "built")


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
