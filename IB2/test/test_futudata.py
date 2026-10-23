"""download/futudata.py 的离线单测（假 OpenQuoteContext，不连 OpenD）。"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import futudata as fd  # noqa: E402
from futu import RET_ERROR, RET_OK  # noqa: E402


def frame(sym, days, n=3):
    """每天 n 根（04:01 起），列与类型照 SDK：code / name / time_key 为 string。"""
    rows = [(f'US.{sym}', 'x', f'{d} 04:0{i + 1}:00', 1.0, 2.0, 10.0) for d in days for i in range(n)]
    return pd.DataFrame(rows, columns=['code', 'name', 'time_key', 'open', 'close', 'volume']).astype(
        {'code': 'string', 'name': 'string', 'time_key': 'string'})


class FakeQ:
    """按请求区间返回每月 1 号、15 号的数据；EMPTY 全空；GAP 只有区间里的第一个月有数据。"""

    def __init__(self, replies=None):
        self.calls, self.replies = [], list(replies or [])

    def request_history_kline(self, code, start, end, **kw):
        self.calls.append((code, start, end, kw))
        if self.replies:
            return self.replies.pop(0)
        sym = code[3:]
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        ms = fd.months((a.year, a.month), (b.year, b.month))
        if sym == 'EMPTY':
            ms = []
        elif sym == 'GAP':
            ms = ms[:1]
        days = [f'{y}-{m:02d}-{d:02d}' for y, m in ms for d in (1, 15)]
        return RET_OK, frame(sym, days), None


class Limiter:
    def acquire(self):
        pass


class TestPaths(unittest.TestCase):
    def test_month_path_and_bounds(self):
        root = Path('/r')
        self.assertEqual(fd.month_path('SPY', 2024, 4, root).as_posix(),
                         '/r/ohlc_1m/underlying=SPY/year=2024/month=04/SPY_ohlc_1m_ext_202404.parquet')
        self.assertEqual([str(x) for x in fd.month_bounds(2024, 2)], ['2024-02-01', '2024-02-29'])
        self.assertEqual([str(x) for x in fd.month_bounds(2025, 12)], ['2025-12-01', '2025-12-31'])

    def test_months_cross_year(self):
        self.assertEqual(fd.months((2025, 11), (2026, 2)), [(2025, 11), (2025, 12), (2026, 1), (2026, 2)])


class TestTodo(unittest.TestCase):
    def test_grouped_by_calendar_quarter(self):
        with tempfile.TemporaryDirectory() as d:
            jobs = fd.todo(['SPY'], (2025, 11), (2026, 4), Path(d))
            self.assertEqual(jobs, [('SPY', ((2025, 11), (2025, 12))), ('SPY', ((2026, 1), (2026, 2), (2026, 3))),
                                    ('SPY', ((2026, 4),))])

    def test_skips_existing_and_nodata(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            p = fd.month_path('SPY', 2026, 1, root)
            p.parent.mkdir(parents=True)
            p.touch()
            n = fd.month_path('SPY', 2026, 2, root).with_suffix('.nodata')
            n.parent.mkdir(parents=True)
            n.touch()
            self.assertEqual(fd.todo(['SPY'], (2026, 1), (2026, 3), root), [('SPY', ((2026, 3),))])

    def test_request_range_is_quarter_aligned(self):
        # 起点固定在季度第一天（服务器按请求起点决定半天市盘后的补位，见模块说明）；终点到最后一个要的月
        self.assertEqual(fd.request_range(((2026, 8), (2026, 9))), (date(2026, 7, 1), date(2026, 9, 30)))
        self.assertEqual(fd.request_range(((2026, 1),)), (date(2026, 1, 1), date(2026, 1, 31)))


class TestFetch(unittest.TestCase):
    def test_raw_columns_kept_and_request_params(self):
        q = FakeQ()
        df = fd.fetch(q, 'QQQ', date(2026, 7, 1), date(2026, 9, 30), Limiter())
        self.assertEqual(df.columns, ['code', 'name', 'time_key', 'open', 'close', 'volume'])
        self.assertEqual(df.schema['time_key'], pl.String)
        code, a, b, kw = q.calls[0]
        self.assertEqual((code, a, b), ('US.QQQ', '2026-07-01', '2026-09-30'))
        self.assertTrue(kw['extended_time'])
        self.assertIsNone(kw['max_count'])
        from futu import AuType, KLType
        self.assertEqual(kw['autype'], AuType.NONE)
        self.assertEqual(kw['ktype'], KLType.K_1M)

    def test_retry_on_rate_limit_then_ok(self):
        waits = []
        q = FakeQ([(RET_ERROR, '获取历史K线频率太高，请求失败，每30秒最多60次。', None)])
        df = fd.fetch(q, 'SPY', date(2026, 1, 1), date(2026, 1, 31), Limiter(), sleep=waits.append)
        self.assertEqual(df.height, 6)
        self.assertEqual(waits, [30.0])

    def test_quota_error_not_retried(self):
        q = FakeQ([(RET_ERROR, '历史K线额度不足', None)])
        with self.assertRaises(RuntimeError):
            fd.fetch(q, 'SPY', date(2026, 1, 1), date(2026, 1, 31), Limiter(), sleep=lambda s: None)
        self.assertEqual(len(q.calls), 1)


class TestRateLimiter(unittest.TestCase):
    def test_window(self):
        t = [0.0]
        slept = []

        def sleep(s):
            slept.append(s)
            t[0] += s
        r = fd.RateLimiter(2, 30.0, clock=lambda: t[0], sleep=sleep)
        r.acquire()
        t[0] = 10.0
        r.acquire()
        r.acquire()                      # 第 3 次要等到第 1 次满 30 s
        self.assertEqual(slept, [20.0])


class TestDownload(unittest.TestCase):
    def test_one_request_per_quarter_split_into_months(self):
        with tempfile.TemporaryDirectory() as d:
            root, q = Path(d), FakeQ()
            st = fd.download(q, fd.todo(['QQQ'], (2026, 7), (2026, 9), root), workers=2, limiter=Limiter(), root=root)
            self.assertEqual(len(q.calls), 1)
            self.assertEqual((st['ok'], st['nodata'], st['rows']), (3, 0, 18))
            for m in (7, 8, 9):
                got = pl.read_parquet(fd.month_path('QQQ', 2026, m, root))
                want = pl.from_pandas(frame('QQQ', [f'2026-{m:02d}-01', f'2026-{m:02d}-15']))
                self.assertTrue(got.equals(want), m)          # 列、类型、行序与单独请求这个月相同
            self.assertEqual(list(root.rglob('*.tmp')), [])

    def test_only_missing_months_written_and_empty_months_nodata(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            keep = fd.month_path('GAP', 2026, 8, root)
            keep.parent.mkdir(parents=True)
            keep.write_bytes(b'old')
            jobs = fd.todo(['GAP', 'EMPTY'], (2026, 7), (2026, 9), root)
            st = fd.download(FakeQ(), jobs, workers=2, limiter=Limiter(), root=root)
            self.assertEqual(keep.read_bytes(), b'old')        # 已有的月份不覆盖
            self.assertTrue(fd.month_path('GAP', 2026, 7, root).exists())
            self.assertTrue(fd.month_path('GAP', 2026, 9, root).with_suffix('.nodata').exists())
            for m in (7, 8, 9):
                self.assertTrue(fd.month_path('EMPTY', 2026, m, root).with_suffix('.nodata').exists())
            self.assertEqual((st['ok'], st['nodata']), (1, 4))


if __name__ == '__main__':
    unittest.main()
