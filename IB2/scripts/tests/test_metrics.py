"""指标按标准约定（记录 7）：起始本金为基数、回撤含起点、Sharpe 用 ddof=1。"""
import math
import unittest
from datetime import date, timedelta

import polars as pl

from scripts import spec
from scripts.evaluate.metrics import curve, summary, weekly_returns, yearly_returns
from scripts.engine.result import EQUITY_SCHEMA, Result, TRADE_SCHEMA, EVENT_SCHEMA


def result(values, start=date(2025, 1, 2), capital=100.0):
    days = [start + timedelta(days=i) for i in range(len(values))]
    eq = pl.DataFrame({"date": days, "equity": values, "cash": values, "inplay": [0.0] * len(values),
                       "n_pos": [0] * len(values)}, schema=EQUITY_SCHEMA)
    return Result(eq, pl.DataFrame(schema=TRADE_SCHEMA), pl.DataFrame(schema=EVENT_SCHEMA),
                  dict(capital=capital, window=[str(days[0]), str(days[-1])]))


class Curve(unittest.TestCase):
    def test_prepends_capital(self):
        c = curve(result([110.0, 99.0]))
        self.assertEqual(c["equity"].to_list(), [100.0, 110.0, 99.0])


class Summary(unittest.TestCase):
    def test_drawdown_from_start(self):
        s = summary(result([90.0, 95.0]))                    # 第一天就跌：回撤从起点 100 算
        self.assertAlmostEqual(s["maxdd"], -0.10)

    def test_drawdown_peak(self):
        s = summary(result([120.0, 90.0, 130.0]))
        self.assertAlmostEqual(s["maxdd"], 90 / 120 - 1)

    def test_cagr_from_capital(self):
        n = 366
        s = summary(result([100.0] * (n - 1) + [121.0]))
        yrs = n / spec.YEAR_DAYS
        self.assertAlmostEqual(s["cagr"], 1.21 ** (1 / yrs) - 1)
        self.assertAlmostEqual(s["ret"], 0.21)

    def test_sharpe_and_calmar(self):
        v = [101.0, 100.0, 102.0, 101.0]
        s = summary(result(v))
        r = [101 / 100 - 1, 100 / 101 - 1, 102 / 100 - 1, 101 / 102 - 1]
        m = sum(r) / 4
        sd = math.sqrt(sum((x - m) ** 2 for x in r) / 3)
        self.assertAlmostEqual(s["sharpe"], m / sd * math.sqrt(spec.ANN_DAYS))
        self.assertAlmostEqual(s["calmar"], s["cagr"] / -s["maxdd"])
        self.assertAlmostEqual(s["worst_day"], 100 / 101 - 1)

    def test_flat_has_no_calmar(self):
        s = summary(result([100.0, 100.0]))
        self.assertIsNone(s["calmar"])


class Periods(unittest.TestCase):
    def test_yearly(self):
        days = [date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 2), date(2025, 12, 31)]
        eq = pl.DataFrame({"date": days, "equity": [100.0, 110.0, 99.0, 121.0]})
        y = yearly_returns(eq, capital=100.0)
        self.assertEqual(y["year"].to_list(), [2024, 2025])
        self.assertAlmostEqual(y["ret"][0], 0.10)
        self.assertAlmostEqual(y["ret"][1], 121 / 110 - 1)

    def test_weekly(self):
        days = [date(2025, 1, 6), date(2025, 1, 7), date(2025, 1, 13)]   # 两个 ISO 周
        eq = pl.DataFrame({"date": days, "equity": [101.0, 102.0, 51.0]})
        w = weekly_returns(eq, capital=100.0)
        self.assertEqual(w.height, 2)
        self.assertAlmostEqual(w["ret"][0], 0.02)
        self.assertAlmostEqual(w["ret"][1], -0.5)


if __name__ == "__main__":
    unittest.main()
