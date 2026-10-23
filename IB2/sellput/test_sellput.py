"""离线单测：合成日历与合成期权链，手算对账。运行：python -m unittest IB2/sellput/test_sellput.py"""
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import margin as M  # noqa: E402
import options as O  # noqa: E402
import thetadl as T  # noqa: E402  margin 已把 IB2/download 加进 sys.path


def daily(closes, start=date(2026, 3, 30), skip=()):
    """从周一 start 起的工作日（跳过 skip），high = close+1，low = close-1，open = close。"""
    ds, d = [], start
    while len(ds) < len(closes):
        if d.weekday() < 5 and d not in skip:
            ds.append(d)
        d += timedelta(days=1)
    return pl.DataFrame({"date": ds, "open": closes, "high": [c + 1 for c in closes],
                         "low": [c - 1 for c in closes], "close": closes, "volume": [1.0] * len(closes)})


GOOD_FRIDAY = date(2026, 4, 3)


class ExpiryCalendar(unittest.TestCase):
    def test_holiday_friday_falls_back_to_thursday(self):
        d = daily([10.0] * 10, skip={GOOD_FRIDAY})
        self.assertEqual(M.expiry_calendar(d["date"].to_list()), [date(2026, 4, 2), date(2026, 4, 10)])

    def test_unfinished_last_week_is_not_an_expiry(self):
        d = daily([10.0] * 8)        # 第二周只到周三
        self.assertEqual(M.expiry_calendar(d["date"].to_list()), [date(2026, 4, 3)])


class Pairs(unittest.TestCase):
    def setUp(self):
        closes = [100.0, 90, 80, 85, 70, 72, 60, 65, 66, 50]    # 两整周
        self.d = daily(closes)
        self.p = M.build_pairs(self.d, ref="close", h_max=10)

    def test_h_counts_trading_days_after_t_including_E(self):
        row = self.p.filter((pl.col("t") == date(2026, 3, 30)) & (pl.col("E") == date(2026, 4, 3)))
        self.assertEqual(row["h"].item(), 4)
        row = self.p.filter((pl.col("t") == date(2026, 3, 30)) & (pl.col("E") == date(2026, 4, 10)))
        self.assertEqual(row["h"].item(), 9)
        self.assertEqual(self.p.filter(pl.col("t") == date(2026, 4, 3))["E"].to_list(), [date(2026, 4, 10)])

    def test_returns_by_hand(self):
        row = self.p.filter((pl.col("t") == date(2026, 3, 31)) & (pl.col("E") == date(2026, 4, 3))).row(0, named=True)
        self.assertAlmostEqual(row["r_settle"], 70 / 90 - 1)
        self.assertAlmostEqual(row["r_path"], 69 / 90 - 1)          # min(low) = 70 - 1
        self.assertTrue(row["prev_ret"] != row["prev_ret"])         # 前一日（3/30）的涨跌要 3/27 收盘，没有 → nan
        row = self.p.filter(pl.col("t") == date(2026, 4, 1)).row(0, named=True)
        self.assertAlmostEqual(row["prev_ret"], 90 / 100 - 1)       # 开仓时已知的是 3/31 的涨跌

    def test_mid_reference(self):
        p = M.build_pairs(self.d, ref="mid")
        self.assertAlmostEqual(p.row(0, named=True)["P_t"], 100.0)   # (101 + 99) / 2

    def test_breach_counts_weeks(self):
        b = M.breach_table(self.p, margins=(0.25,))
        self.assertEqual(b["hit_weeks"].item(), self.p.filter(pl.col("r_settle") < -0.25)["E"].n_unique())


def chain(rows):
    """rows: (date, expiration, strike, bid, ask)"""
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("expiration", pl.Date), ("strike", pl.Float64),
                                                    ("bid", pl.Float64), ("ask", pl.Float64)])


class Backtest(unittest.TestCase):
    """开仓 3/30（周一，S=100），h=4 → 到期 4/3（周五）。m=0.2 → 短腿 80，width=5 → 长腿 75。"""
    t0, E = date(2026, 3, 30), date(2026, 4, 3)

    def puts(self, later):
        rows = [(self.t0, self.E, 75.0, 0.40, 0.50), (self.t0, self.E, 80.0, 1.20, 1.30), (self.t0, self.E, 85.0, 3.0, 3.2)]
        for d, s80, l75 in later:
            rows += [(d, self.E, 80.0, *s80), (d, self.E, 75.0, *l75)]
        return chain(rows)

    def trade(self, closes, later, **kw):
        return O.filled(O.backtest(daily(closes), self.puts(later), m=0.2, width=5, h=4, **kw)).row(0, named=True)

    def test_take_profit(self):
        # credit = 1.20 - 0.50 = 0.70；4/1 平仓成本 = ask_s - bid_l = 0.20 - 0.10 = 0.10 ≤ 0.14
        r = self.trade([100, 100, 100, 100, 100], [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3)),
                                                 (date(2026, 4, 1), (0.1, 0.2), (0.1, 0.15))], fee=0.65)
        self.assertEqual((r["exit"], r["exit_date"], r["hold"]), ("tp", date(2026, 4, 1), 2))
        self.assertAlmostEqual(r["credit"], 0.70)
        self.assertAlmostEqual(r["pnl"], (0.70 - 0.10) * 100 - 0.65 * 4)
        self.assertAlmostEqual(r["capital"], (5 - 0.70) * 100)

    def test_expiry_otm(self):
        r = self.trade([100, 100, 100, 100, 95], [])
        self.assertEqual(r["exit"], "expiry_otm")
        self.assertAlmostEqual(r["pnl"], 70.0)

    def test_expiry_itm_spread_loss_capped(self):
        r = self.trade([100, 90, 80, 75, 70], [])
        self.assertEqual(r["exit"], "expiry_itm")
        self.assertAlmostEqual(r["pnl"], (0.70 - 5) * 100)
        self.assertAlmostEqual(r["ret"], -1.0)

    def test_csp_capital_and_skip_rows(self):
        tr = O.backtest(daily([100] * 5), self.puts([]), m=0.2, width=None, h=4)
        self.assertEqual(O.filled(tr)["capital"].item(), 8000.0)
        tr = O.backtest(daily([100] * 5), self.puts([]), m=0.2, width=5, h=4, iv_min=50.0)
        self.assertEqual(tr["exit"].to_list(), ["skip:iv_filter"])
        self.assertEqual(O.summarize(tr), {"attempts": 1, "n": 0})


class ThetaStockCache(unittest.TestCase):
    """原始股票响应只在读取时转换；不生成派生年文件。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(M, "CACHE", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.root = Path(self.tmp.name)
        session = T.SingleSession
        p = patch.object(T, 'SingleSession', lambda cache=Path(self.tmp.name): session(cache))
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(T, 'REQUEST_LOCK', Path(self.tmp.name) / 'request.lock')
        p.start()
        self.addCleanup(p.stop)

    def write(self, y, m):
        """hive stock_eod 的一个整月文件：SDK 原始列与时间戳，不带 source 或研究 date 列。"""
        a = date(y, m, 1)
        b = (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        ds = [a + timedelta(days=i) for i in range((b - a).days + 1)]
        df = pl.DataFrame({"created": [datetime(d.year, d.month, d.day, 17, 15) for d in ds],
                           "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1})
        M.hive.write(df, "stock_eod", "XYZ", f"XYZ_stock_eod_{a:%Y%m}.parquet", y, m, self.root)

    def test_existing_range_files_are_read_without_network(self):
        for y, m in [(2023, m) for m in range(6, 13)] + [(2024, m) for m in range(1, 13)]:
            self.write(y, m)
        before = sorted(p.name for p in self.root.rglob("*.parquet"))
        with patch.object(T, "make_client", side_effect=AssertionError("network")):
            df = M._theta_stock("XYZ", date(2023, 7, 1), date(2024, 12, 31))
        self.assertEqual(df.height, (date(2024, 12, 31) - date(2023, 7, 1)).days + 1)
        self.assertTrue(df["date"].is_sorted())
        self.assertEqual(df["source"].unique().to_list(), ["theta"])
        self.assertEqual(sorted(p.name for p in self.root.rglob("*.parquet")), before)     # 不生成派生文件

    def test_gap_downloads_only_missing_months(self):
        for m in range(1, 6):
            self.write(2024, m)
        calls = []
        class Client:
            def stock_history_eod(inner, sym, a, b):
                calls.append((a, b))
                ds = [a + timedelta(days=i) for i in range((b - a).days + 1)]
                return pl.DataFrame({"created": [datetime(d.year, d.month, d.day, 17, 15) for d in ds],
                                     "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1})
        with patch.object(T, "make_client", return_value=Client()):
            df = M._theta_stock("XYZ", date(2024, 1, 1), date(2024, 8, 1))
        self.assertEqual(calls, [(date(2024, 6, 1), date(2024, 6, 30)), (date(2024, 7, 1), date(2024, 7, 31)),
                                 (date(2024, 8, 1), date(2024, 8, 31))])
        self.assertEqual(df.height, (date(2024, 8, 1) - date(2024, 1, 1)).days + 1)
        self.assertTrue(M.hive.path("stock_eod", "XYZ", "XYZ_stock_eod_202408.parquet", 2024, 8, self.root).exists())


if __name__ == "__main__":
    unittest.main()
