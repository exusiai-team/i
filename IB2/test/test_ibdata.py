"""IB2/test/test_ibdata.py —— 离线单测：假网关模拟实测过的 IB 语义，翻页结果必须精确。

跑法： ./.venv/Scripts/python.exe -m unittest discover -s IB2/test -p "test_*.py"
"""
from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import date, datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "download"))
import ibdata as M  # noqa: E402
from ib_async import BarData, ContFuture, RequestError, Stock  # noqa: E402

ET = ZoneInfo("US/Eastern")
HOLIDAYS = {date(2024, 1, 1), date(2025, 1, 9), date(2026, 9, 7), date(2026, 7, 3)}
FIRST = date(2010, 3, 11)  # 上市日


def sessions(lo: date, hi: date) -> list[date]:
    return [lo + timedelta(i) for i in range((hi - lo).days + 1)
            if (lo + timedelta(i)).weekday() < 5 and lo + timedelta(i) not in HOLIDAYS and lo + timedelta(i) >= FIRST]


def mk(t) -> BarData:
    return BarData(date=t, open=1.0, high=2.0, low=0.5, close=1.5, volume=100.0, average=1.4, barCount=10)


class FakeIB:
    """假网关。semantics="count"：duration 按交易日/交易时间往回数（实测口径）；"calendar"：按墙钟往回数。"""
    N = {"D": 1, "W": 5, "M": 21, "Y": 262}  # 实测 1 Y 按自然年回看（≈252 个交易日 = 365 天）
    SPAN = {"S": 1, "D": 86400, "W": 7 * 86400, "M": 28 * 86400, "Y": 365 * 86400}

    def __init__(self, semantics="count", step=None, contfut=False):
        self.semantics, self.step, self.contfut = semantics, step, contfut
        self.RaiseRequestErrors, self.calls = False, []

    def qualifyContracts(self, c):
        return [c]

    def reqContractDetails(self, c):
        return [mock.Mock(timeZoneId="US/Eastern", liquidHours="", tradingHours="")]

    def reqHistoricalData(self, contract, endDateTime, durationStr, barSizeSetting, **kw):
        self.calls.append((endDateTime, durationStr))
        assert kw["formatDate"] == 1
        assert durationStr in {s[0] for s in M.STEPS}, durationStr
        n, unit = durationStr.split()
        cur = datetime.now(ET) if endDateTime == "" else endDateTime.astimezone(ET)
        if self.contfut:
            assert endDateTime == ""
        if self.step is None:  # 日线：date 类型，endDateTime 排他
            days = sessions(date(2009, 1, 1), cur.date() - timedelta(1))
            if self.semantics == "count":
                return [mk(x) for x in days[-int(n) * self.N[unit]:]]
            lo = cur.date() - timedelta(seconds=int(n) * self.SPAN[unit])
            return [mk(x) for x in days if x >= lo]
        ts = [datetime.combine(x, time(9, 30), ET) + timedelta(seconds=self.step * i)
              for x in sessions(cur.date() - timedelta(40), cur.date()) for i in range(23400 // self.step)]
        ts = [t for t in ts if t < cur]
        if self.semantics == "calendar":
            ts = [t for t in ts if t >= cur - timedelta(seconds=int(n) * self.SPAN[unit])]
        elif unit == "S":
            ts = ts[-(int(n) // self.step):]
        else:
            keep = sorted({t.date() for t in ts})[-int(n) * self.N[unit]:]
            ts = [t for t in ts if t.date() in keep]
        return [mk(t) for t in ts]  # formatDate=1：带交易所时区


def fetch(ib, start, end, bar="1 day", contract=None):
    return M.fetch(ib, contract or Stock("SOXL", "SMART", "USD"), start, end, bar, drop_forming=False)


@mock.patch.object(M._time, "sleep", lambda s: None)
class TestDaily(unittest.TestCase):
    def check(self, start, end):
        for sem in ("count", "calendar"):
            df = fetch(FakeIB(sem), start, end)
            self.assertEqual(df["date"].to_list(), sessions(start, end), (sem, start, end))

    def test_exact_ranges(self):
        self.check(date(2026, 8, 1), date(2026, 8, 20))    # 单页
        self.check(date(2024, 1, 1), date(2026, 9, 1))     # 跨年多页，start 是假日
        self.check(date(2025, 12, 29), date(2026, 1, 5))   # 跨年边界
        self.check(date(2026, 9, 5), date(2026, 9, 7))     # 周末 + 劳动节 → 空
        self.check(date(2009, 6, 1), date(2010, 4, 1))     # 早于上市日：收敛到上市日

    def test_only_step_size_durations_and_year_cap(self):
        ib = FakeIB()
        fetch(ib, date(2024, 1, 1), date(2026, 9, 1))
        self.assertEqual([c[1] for c in ib.calls], ["1 Y"] * len(ib.calls))

    def test_future_range_sends_nothing(self):
        ib = FakeIB()
        self.assertTrue(fetch(ib, date(2099, 1, 1), date(2099, 2, 1)).is_empty())
        self.assertEqual(ib.calls, [])

    def test_week_and_month_are_resampled_from_daily(self):
        start, end = date(2026, 6, 1), date(2026, 8, 31)
        daily = fetch(FakeIB(), start, end)
        week = fetch(FakeIB(), start, end, "1 week")
        self.assertEqual(week["date"].to_list()[:2], [date(2026, 6, 5), date(2026, 6, 12)])
        self.assertEqual(week["volume"].sum(), daily["volume"].sum())
        month = fetch(FakeIB(), start, end, "1 month")
        self.assertEqual(month["date"].to_list(), [date(2026, 6, 30), date(2026, 7, 31), date(2026, 8, 31)])
        self.assertEqual(month["bar_count"].to_list(), [220, 220, 210])


@mock.patch.object(M._time, "sleep", lambda s: None)
class TestIntraday(unittest.TestCase):
    def test_exact_over_weekend_and_holiday(self):
        for sem in ("count", "calendar"):
            df = fetch(FakeIB(sem, step=300), date(2026, 9, 3), date(2026, 9, 9), "5 mins")
            self.assertEqual(df.height, 78 * 4, sem)  # 9/3 9/4 9/8 9/9；9/7 是劳动节
            self.assertTrue(df["date"].is_sorted() and df["date"].n_unique() == df.height)

    def test_datetime_bounds_are_half_open(self):
        df = fetch(FakeIB(step=60), datetime(2026, 9, 8, 10, 0), datetime(2026, 9, 8, 11, 0), "1 min")
        self.assertEqual(df.height, 60)
        self.assertEqual(df["date"][0], datetime(2026, 9, 8, 10, 0, tzinfo=ET))


@mock.patch.object(M._time, "sleep", lambda s: None)
class TestErrors(unittest.TestCase):
    def raising(self, code, msg):
        ib = FakeIB()
        ib.reqHistoricalData = mock.Mock(side_effect=RequestError(1, code, msg))
        return ib

    def test_localized_no_data_is_empty(self):
        msg = "\\u5386\\u53f2\\u5e02\\u573a\\u6570\\u636e\\u670d\\u52a1\\u9519\\u8bef\\u4fe1\\u606f:HMDS\\u67e5\\u8be2\\u672a\\u8fd4\\u56de\\u6570\\u636e"
        self.assertEqual(M.hist(self.raising(162, msg), None, barSizeSetting="1 day"), [])

    def test_other_errors_raise_after_retries(self):
        ib = self.raising(162, "No historical market data for EUR/CASH/TRADES")
        with self.assertRaises(RequestError):
            fetch(ib, date(2026, 8, 1), date(2026, 8, 20))
        self.assertEqual(ib.reqHistoricalData.call_count, 3)

    def test_timeout_is_not_empty(self):
        ib = FakeIB()
        ib.reqHistoricalData = mock.Mock(return_value=[])
        with self.assertRaises(TimeoutError):
            M.hist(ib, None, timeout=0, barSizeSetting="1 day")

    def test_contfut_single_request_or_explicit_failure(self):
        today = datetime.now(ET).date()
        df = fetch(FakeIB(contfut=True), today - timedelta(20), today, contract=ContFuture("ES", "CME"))
        self.assertEqual(df.height, len(sessions(today - timedelta(20), today - timedelta(1))))
        with self.assertRaisesRegex(ValueError, "CONTFUT cannot page"):
            fetch(FakeIB(contfut=True, step=1800), today - timedelta(60), today - timedelta(30), "30 mins",
                  ContFuture("ES", "CME"))  # 单请求够不到 start 就必须报错

    def test_default_what_is_trades(self):
        ib = FakeIB()
        ib.reqHistoricalData = mock.Mock(side_effect=lambda c, **kw: [] if kw["whatToShow"] == "TRADES" else 1 / 0)
        fetch(ib, date(2026, 8, 1), date(2026, 8, 20))


class TestPlan(unittest.TestCase):
    def test_one_minute_is_cut_into_weeks(self):
        s, e = datetime(2026, 8, 1, tzinfo=ET), datetime(2026, 9, 2, tzinfo=ET)
        pages = M.plan(s, e, 60)
        self.assertEqual([d for _, d in pages], ["1 W"] * 5)  # 32 天 = 4 周 + 4 天（剩余 4 天也要用 1 W）
        self.assertEqual(pages[0][0], e)

    def test_measured_largest_step_per_bar(self):
        s = datetime(2025, 1, 1, tzinfo=ET)
        durs = lambda days, bar: {d for _, d in M.plan(s, s + timedelta(days), bar)}
        self.assertEqual(durs(1, 1), {"1800 S"})    # 1 secs 硬上限
        self.assertEqual(durs(3, 5), {"1 D"})
        self.assertEqual(durs(4, 15), {"2 D"})
        self.assertEqual(durs(14, 30), {"1 W"})
        self.assertEqual(durs(56, 120), {"1 M"})
        self.assertEqual(durs(56, 1800), {"1 M"})   # 30 mins 用 1 Y 实测 34s，不如 12 页 1 M
        self.assertEqual(durs(730, 3600), {"1 Y"})


class TestPace(unittest.TestCase):
    """假时钟：sleep 推进时钟。断言 IB 对 ≤30 秒 bar 的三条限流都不违规，且不多等。"""

    def run_pace(self, reqs, cost=1):
        clock, sent = [0.0], []
        with mock.patch.object(M._time, "monotonic", lambda: clock[0]), \
                mock.patch.object(M._time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
                mock.patch.object(M, "_SENT", M.deque()):
            for r in reqs:
                M.pace(r, cost)
                sent.append(clock[0])
                clock[0] += 0.5  # 每个请求本身耗时
        return sent

    def test_windows(self):
        sent = self.run_pace(range(61))
        self.assertTrue(all(sent[i + 5] - sent[i] >= 2 for i in range(56)))  # 2s 内最多 5 次
        self.assertGreaterEqual(sent[60] - sent[0], 600)                     # 第 61 次等满 10 分钟
        self.assertLess(sent[59] - sent[0], 30)                              # 前 60 次不空等

    def test_identical_and_bid_ask(self):
        sent = self.run_pace(["a", "a"])
        self.assertGreaterEqual(sent[1] - sent[0], 15)
        sent = self.run_pace(range(31), cost=2)
        self.assertGreaterEqual(sent[30] - sent[0], 600)                     # BID_ASK 算 2 次：30 次就到顶


class TestPath(unittest.TestCase):
    def test_default_path_is_unchanged_for_stock_daily(self):
        p = M.default_path(Stock("SOXL", "SMART", "USD"), date(2024, 1, 1), date(2026, 9, 1), "1 day", None, True)
        self.assertEqual(p.name, "SOXL_1d_20240101_20260901.parquet")
        self.assertEqual(p.parent.relative_to(M.LOCAL).as_posix(), "ib_1d/underlying=SOXL")


if __name__ == "__main__":
    unittest.main()
