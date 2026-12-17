"""thetadl 离线测试：假客户端，不联网。python -B -m unittest discover -s IB2/test -p 'test_thetadl*.py' -v"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T  # noqa: E402


def _ymd(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _raw(a: date, b: date) -> pl.DataFrame:
    """thetadatadx 原生格式的 EOD（date + created_ms_of_day、整数 expiration、right 'P'）。"""
    days = [a + timedelta(days=i) for i in range((b - a).days + 1)]
    return pl.DataFrame({
        "created_ms_of_day": [62_100_000] * len(days), "date": [_ymd(d) for d in days],
        "expiration": [_ymd(d + timedelta(days=7)) for d in days], "strike": [100.0] * len(days),
        "right": ["P"] * len(days), "bid": [1.0] * len(days), "ask": [1.1] * len(days), "close": [1.05] * len(days),
        "volume": [1] * len(days), "bid_size": [1] * len(days), "ask_size": [1] * len(days)},
        schema_overrides={"created_ms_of_day": pl.Int32, "date": pl.Int32, "expiration": pl.Int32})


def _days(df: pl.DataFrame) -> pl.Series:
    return df["date"].cast(pl.String).str.to_date("%Y%m%d")


class Fake:
    """> max_days 天的请求报"太大"；flaky 次数内先报瞬时错误；nodata 里的月份报无数据。"""

    def __init__(self, max_days=40, flaky=0, nodata=()):
        self.max_days, self.flaky, self.nodata, self.calls = max_days, flaky, set(nodata), []

    def option_history_eod(self, start_date, end_date, symbol, expiration, right, max_dte, strike_range):
        self.calls.append((symbol, start_date, end_date, max_dte, strike_range))
        if self.flaky > 0:
            self.flaky -= 1
            raise RuntimeError("StatusCode.UNAVAILABLE connection reset")
        if (end_date - start_date).days > self.max_days:
            raise RuntimeError("LARGE_REQUEST: the request asking for too much data")
        df = _raw(start_date, end_date).filter(
            ~pl.struct(y=pl.col("date") // 10000, m=pl.col("date") // 100 % 100)
            .map_elements(lambda r: (r["y"], r["m"]) in self.nodata, return_dtype=pl.Boolean))
        if df.is_empty():      # 真实服务端：区间内完全没有数据才报 NoData
            raise RuntimeError("NoDataFoundError No data found for request")
        return df


class BasicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        p = patch.object(T, 'OVERSUB', 1)
        p.start()
        self.addCleanup(p.stop)

    def test_plan_series_names_and_hive_paths(self):
        tmp = self.tmp
        jobs = T.plan_series("option-eod", ["SPXW"], date(2023, 6, 1), date(2023, 8, 31),
                             {"max_dte": 60, "right": "both"}, tmp)
        self.assertEqual([j.path.name for j in jobs], [f"SPXW_eod_dte60_2023{m:02d}.parquet" for m in (6, 7, 8)])
        # strike_range 的文件名不能被 "SPXW_eod_dte60_*" 通配到
        j2 = T.plan_series("option-eod", ["SPXW"], date(2023, 6, 1), date(2023, 6, 30),
                           {"max_dte": 60, "strike_range": 40, "right": "both"}, tmp)
        self.assertEqual(j2[0].path.name, "SPXW_eod_sr40_dte60_202306.parquet")
        self.assertFalse(Path(j2[0].path.name).match("SPXW_eod_dte60_*.parquet"))
        # 写进年分区（option_eod 一年一个区间文件，月文件写完才并）；被 --end 截断的月、未走完的当月都不下（分区里只有整月）
        self.assertEqual(jobs[0].path.parent, tmp / "option_eod" / "underlying=SPXW" / "year=2023")
        self.assertEqual(T.plan_series("option-eod", ["SPY"], date(2023, 6, 1), date(2023, 6, 15), {"max_dte": 5}, tmp), [])
        j4 = T.plan_series("option-eod", ["SPY"], T.last_complete_day().replace(day=1), date(2100, 1, 1),
                           {"max_dte": 5}, tmp)
        self.assertTrue(all(j.b == T._month_end(j.a) for j in j4))
        # 起点取整到月初
        j5 = T.plan_series("option-eod", ["SPY"], date(2023, 6, 10), date(2023, 7, 31), {"max_dte": 5}, tmp)
        self.assertEqual([(j.a, j.b) for j in j5], [(date(2023, 6, 1), date(2023, 6, 30)), (date(2023, 7, 1), date(2023, 7, 31))])

    def test_plan_series_partial_keeps_exact_window(self):
        """--partial（2026-12-17）：起点不取整、末月不必走完；只许写单独的数据根。"""
        tmp = self.tmp
        jobs = T.plan_series("option-eod", ["SPY"], date(2023, 6, 10), date(2023, 7, 14), {"max_dte": 5}, tmp, partial=True)
        self.assertEqual([(j.a, j.b) for j in jobs], [(date(2023, 6, 10), date(2023, 6, 30)), (date(2023, 7, 1), date(2023, 7, 14))])
        self.assertEqual(jobs[1].path.name, "SPY_eod_dte5_202307.parquet")
        with self.assertRaises(ValueError):
            T.plan_series("option-eod", ["SPY"], date(2023, 6, 10), date(2023, 6, 14), {"max_dte": 5}, None, partial=True)
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            T.main(["option-eod", "SPY:5", "--start", "2023-06-10", "--end", "2023-06-14", "--partial", "--plan"])

    def test_last_complete_day_weekend_counts_today(self):
        for today, want in ((date(2026, 10, 30), date(2026, 10, 29)),      # 周五：当天 EOD 可能没出
                            (date(2026, 10, 31), date(2026, 10, 31)),      # 周六：没有交易，当天走完
                            (date(2026, 11, 1), date(2026, 11, 1)),        # 周日
                            (date(2026, 11, 2), date(2026, 11, 1))):       # 周一
            with patch.object(T, 'et_today', return_value=today):
                self.assertEqual(T.last_complete_day(), want)
        with patch.object(T, 'et_today', return_value=date(2026, 10, 31)):    # 周六：10 月是整月，能排
            jobs = T.plan_series("option-eod", ["SPY"], date(2026, 10, 1), date(2026, 10, 31), {"max_dte": 5}, self.tmp)
        self.assertEqual([(j.a, j.b) for j in jobs], [(date(2026, 10, 1), date(2026, 10, 31))])

    def test_quarter_split_retry_nodata(self):
        tmp = self.tmp
        fake = Fake(max_days=40, flaky=1, nodata={(2023, 8)})
        logs = []
        dl = T.Downloader(fake, retries=2, log=logs.append, slots=1)   # 请求次数断言依赖串行学习块长（OVERSUB 已设为 1）
        # 切块逻辑与端点无关：直接给季度块（plan_series 只出整月）
        jobs = [T.Job("option-eod", "QQQ", a, b, tmp / "QQQ" / f"QQQ_eod_dte30_{a:%Y%m%d}_{b:%Y%m%d}.parquet", {"max_dte": 30})
                for a, b in ((date(2023, 6, 1), date(2023, 6, 30)), (date(2023, 7, 1), date(2023, 9, 30)))]
        with patch.object(T.time, 'sleep'):
            st = dl.run(jobs)
        self.assertEqual(st["ok"], len(jobs), st)
        self.assertFalse(st["fail"], st)
        q2 = pl.read_parquet(jobs[0].path)          # 2023-06 一块：30 天 ≤ 40 → 一次（外加一次瞬时错误重试）
        self.assertEqual((_days(q2).min(), _days(q2).max()), (date(2023, 6, 1), date(2023, 6, 30)))
        q3 = pl.read_parquet(jobs[1].path)          # 7–9 月：92 天 > 40 → 逐层二分；8 月没数据
        self.assertEqual(_days(q3).n_unique(), 31 + 30)
        self.assertEqual(_days(q3).max(), date(2023, 9, 30))
        self.assertEqual(len([c for c in fake.calls if c[1] >= date(2023, 7, 1)]), 6)   # 学习安全块长，少一次过大请求
        self.assertTrue(any("split" in s for s in logs) and any("retry" in s for s in logs))
        n = len(fake.calls)
        self.assertEqual(dl.run(jobs)["ok"], 0)     # 第二次全部命中缓存，不再请求
        self.assertEqual(len(fake.calls), n)

    def test_nodata_marker(self):
        fake = Fake(nodata={(2023, 6)})
        dl = T.Downloader(fake, log=lambda s: None)
        jobs = T.plan_series("option-eod", ["XYZ"], date(2023, 6, 1), date(2023, 6, 30), {"max_dte": 5}, self.tmp)
        dl.run(jobs)
        self.assertTrue(jobs[0].nodata.exists() and not jobs[0].path.exists() and jobs[0].done())

    def test_events(self):
        tmp = self.tmp
        ev = pl.DataFrame({"sym": ["AAPL", "MSFT"], "entry": [date(2024, 1, 31), date(2024, 1, 30)],
                           "exit": [date(2024, 2, 1), date(2024, 1, 31)]})
        f = tmp / "ev.parquet"
        ev.write_parquet(f)
        jobs = T.plan_events(f, {"max_dte": 21, "right": "both"}, tmp / "earn")
        self.assertEqual([j.path.name for j in jobs], ["AAPL_20240131.parquet", "MSFT_20240130.parquet"])
        fake = Fake()
        T.Downloader(fake, log=lambda s: None).run(jobs)
        self.assertTrue(all(j.path.exists() for j in jobs) and all(c[3] == 21 for c in fake.calls))

    def test_second_session_is_refused(self):
        with T.SingleSession(self.tmp):
            with self.assertRaises(SystemExit):
                with T.SingleSession(self.tmp):
                    self.fail("second session must be refused")
        with T.SingleSession(self.tmp):          # 释放后可以再进
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
