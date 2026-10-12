"""评估：配对统计（分块抽样、DSR）、同跌情景、去掉最好一笔 / 一周、逐年、集中度、硬规矩与亮点、trials。"""
import math
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from scripts.engine.result import EQUITY_SCHEMA, EVENT_SCHEMA, TRADE_SCHEMA, Result
from scripts.evaluate import gate, robust, stats, stress, trials


def res(values, start=date(2025, 1, 6), capital=100.0, trades=None):
    days = [start + timedelta(days=i) for i in range(len(values))]
    eq = pl.DataFrame({"date": days, "equity": values, "cash": values, "inplay": [0.0] * len(values),
                       "n_pos": [0] * len(values)}, schema=EQUITY_SCHEMA)
    tr = pl.DataFrame(trades or [], schema=TRADE_SCHEMA)
    return Result(eq, tr, pl.DataFrame(schema=EVENT_SCHEMA), dict(capital=capital, window=[str(days[0]), str(days[-1])]))


def trade(tag, opened, closed, pnl, legs="-1IWM250110P200;+1IWM250110P196", qty=1):
    return dict(id=0, tag=tag, opened=opened, closed=closed, qty=qty, open_net=-1.0, close_net=0.0, risk=300.0,
                pnl=pnl, exit="expiry", fallback=False, expiration=closed.date(), legs=legs)


class Stats(unittest.TestCase):
    def test_block_boot_deterministic_and_centered(self):
        x = np.array([0.01, -0.005, 0.02, 0.0, 0.003, -0.01, 0.015, 0.004])
        m1, m2 = stats.block_boot(x), stats.block_boot(x)
        np.testing.assert_array_equal(m1, m2)
        self.assertAlmostEqual(float(m1.mean()), float(x.mean()), places=3)

    def test_dsr_drops_with_more_trials(self):
        rng = np.random.default_rng(1)
        x = rng.normal(0.003, 0.01, 200)
        self.assertGreater(stats.dsr(x, 1), stats.dsr(x, 600))

    def test_pair(self):
        a = res([101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 111.0, 112.0, 113.0, 114.0])
        b = res([100.5] * 14)
        p = stats.pair(a, b, n_trials=10)
        self.assertEqual(p["weeks"], 2)
        self.assertEqual(p["p_boot"], 1.0)


class Stress(unittest.TestCase):
    def test_same_drop_on_live_book(self):
        # 周一 2025-01-06 开、周五到期的价差，在场期间 IWM 收盘 200：跌 3% → 194，每组亏 400
        t = trade("s", datetime(2025, 1, 6, 13, 30), datetime(2025, 1, 10, 16, 0), 50.0, qty=2)
        r = res([1000.0] * 5, capital=1000.0, trades=[t])
        closes = {("IWM", date(2025, 1, 6) + timedelta(days=i)): 200.0 for i in range(5)}
        out = stress.same_drop(r, lambda u, d: closes.get((u, d)), drops=(0.03,), weekdays=(0, 3, 4))
        self.assertAlmostEqual(out[0.03], -800 / 1000)


class Robust(unittest.TestCase):
    def test_drop_best_trade(self):
        t1 = trade("a", datetime(2025, 1, 6, 13, 30), datetime(2025, 1, 7, 16, 0), 30.0)
        t2 = trade("b", datetime(2025, 1, 8, 13, 30), datetime(2025, 1, 9, 16, 0), 5.0)
        r = res([100.0, 130.0, 130.0, 135.0], trades=[t1, t2])
        adj = robust.without_best_trade(r)
        self.assertEqual(adj.equity["equity"].to_list(), [100.0, 100.0, 100.0, 105.0])

    def test_drop_best_week(self):
        r = res([110.0, 110.0, 110.0, 110.0, 110.0, 110.0, 110.0, 99.0])       # 第一周 +10%，第二周 −10%
        adj = robust.without_best_week(r)
        self.assertAlmostEqual(adj.equity["equity"][-1], 90.0)

    def test_swap_top_days(self):
        # 新方案只在第 2 天多赚 10%，其余天与对照相同；换回 1 天后与对照逐日相同
        a = res([100.0, 110.0, 110.0, 99.0])
        b = res([100.0, 100.0, 100.0, 90.0])
        adj, days = robust.swap_top_days(a, b, k=1)
        self.assertEqual(days, [date(2025, 1, 7)])
        np.testing.assert_allclose(adj.equity["equity"].to_numpy(), b.equity["equity"].to_numpy())
        # 两边各换：领先最多的 k 天与落后最多的 k 天都换回；k 大于实际领先 / 落后的日数时只换有差的那几天
        c = res([100.0, 110.0, 99.0, 99.0])                      # 第 2 天领先，第 3 天落后，第 4 天对照跌 10% 而它持平（领先）
        adj2, days2 = robust.swap_top_days(c, b, k=10)
        self.assertEqual(days2, [date(2025, 1, 7), date(2025, 1, 8), date(2025, 1, 9)])
        np.testing.assert_allclose(adj2.equity["equity"].to_numpy(), b.equity["equity"].to_numpy())
        # k = 1：只换领先最多（第 4 天，ln(1/0.9) > ln 1.1）与落后最多（第 3 天）各一天，第 2 天的领先保留
        adj3, days3 = robust.swap_top_days(c, b, k=1)
        self.assertEqual(days3, [date(2025, 1, 8), date(2025, 1, 9)])
        self.assertAlmostEqual(adj3.equity["equity"][-1], 99.0)

    def test_yearly_and_concentration(self):
        a = res([110.0, 121.0], start=date(2024, 12, 31))
        b = res([105.0, 105.0], start=date(2024, 12, 31))
        y = robust.yearly_vs(a, b)
        self.assertEqual(y["years"], 2)
        self.assertEqual(y["not_worse"], 2)
        t1 = trade("a", datetime(2025, 1, 6), datetime(2025, 1, 7), 30.0)
        t2 = trade("b", datetime(2025, 1, 6), datetime(2025, 1, 7), 10.0)
        c = robust.concentration(res([100.0], trades=[t1, t2]))
        self.assertAlmostEqual(c["top_share"], 0.75)
        self.assertEqual(c["top"], "a")


class Gate(unittest.TestCase):
    def test_hard_rule(self):
        base = dict(cagr=0.50, maxdd=-0.10, calmar=5.0)
        self.assertTrue(gate.hard_rule(dict(cagr=0.55, maxdd=-0.09, calmar=6.1), base)[0])    # 收益高、回撤浅
        self.assertTrue(gate.hard_rule(dict(cagr=0.70, maxdd=-0.12, calmar=5.8), base)[0])    # 回撤深但 Calmar 高
        self.assertFalse(gate.hard_rule(dict(cagr=0.60, maxdd=-0.15, calmar=4.0), base)[0])
        self.assertFalse(gate.hard_rule(dict(cagr=0.45, maxdd=-0.05, calmar=9.0), base)[0])   # 降收益换 Calmar 不算

    def test_judge_needs_swap_check(self):
        # 全段领先只来自一天：换回那天后不再更好 → 不算进步
        a = res([100.0, 120.0, 120.0, 120.0], capital=100.0)
        b = res([100.0, 100.0, 100.0, 101.0], capital=100.0)
        ok, why = gate.judge(a, b)
        self.assertFalse(ok)
        self.assertIn("换回", why)
        # 领先分散在多天：换回最大的 1 天仍更好 → 算进步
        c = res([102.0, 104.0, 106.0, 108.0], capital=100.0)
        d = res([100.0, 100.0, 100.0, 100.0], capital=100.0)
        self.assertTrue(gate.judge(c, d, k=1)[0])


class Trials(unittest.TestCase):
    def test_register_and_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "trials.csv"
            pl.DataFrame({"id": ["T001"], "date": ["2026-09-26"], "direction": ["x"], "n_variants": [3], "saw_oos": ["yes"],
                          "outcome": ["adopted"], "note": [""]}).write_csv(p)
            self.assertEqual(trials.count(p), 3)
            tid = trials.register("weekday_spreads:VS15 新框架", 1, "yes", "pending", "#62", path=p)
            self.assertEqual(tid, "T002")
            self.assertEqual(trials.count(p), 4)


if __name__ == "__main__":
    unittest.main()
