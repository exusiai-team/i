"""盘中端点（option-oi / option-at-time / option-quote）离线验收：原样落盘、逐日分片续传、文件名往返、
.nodata、按到期日拆分、读取视图与超集复用。python -B -m unittest IB2/test/test_thetadl_intraday.py"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl
import pyarrow.parquet as pq
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import thetadl as T  # noqa: E402

NY = 'America/New_York'
QUOTE = {'max_dte': 7, 'interval': '1m', 'start': '0930', 'end': '1600'}


def quotes(d: date, minutes=((9, 30), (9, 31), (15, 50), (16, 0)), expirations=None) -> pl.DataFrame:
    """仿 SDK 的 1 分钟报价：timestamp 为带纽约时区的 ms，首行 bid 为 NaN，供应商列原样保留。"""
    expirations = expirations or [d + timedelta(days=2), d + timedelta(days=9)]
    rows = []
    for e in expirations:
        for right in ('PUT', 'CALL'):
            for h, m in minutes:
                rows.append({'symbol': 'SPY', 'expiration': str(e), 'strike': 500.0, 'right': right,
                             'timestamp': datetime(d.year, d.month, d.day, h, m), 'bid_size': 3, 'bid_exchange': 42,
                             'bid': float('nan') if (h, m) == (9, 30) else 1.0, 'bid_condition': 50, 'ask_size': 4,
                             'ask_exchange': 5, 'ask': 1.1, 'ask_condition': 50})
    df = pl.DataFrame(rows)
    return df.with_columns(pl.col('timestamp').dt.replace_time_zone(NY).dt.cast_time_unit('ms'))


CORRUPT = RuntimeError('StatusCode.INTERNAL Corrupt FIT data: record has more fields than the established tick width')


class Client:
    """单日全链请求；holidays 报无数据；large_days 的 expiration='*' 报请求太大；fail_once 的日期先抛一次致命错误；
    corrupt 里的 (日期, 到期日, 单边, 行权价) 片段报服务端数据损坏，凡是覆盖到它的请求都失败。"""

    def __init__(self, holidays=(), large_days=(), fail_once=(), corrupt=()):
        self.holidays, self.large_days, self.fail_once = set(holidays), set(large_days), set(fail_once)
        self.corrupt = set(corrupt)
        self.calls, self.responses = [], []

    def _check(self, d, expiration, right='both', strike='*'):
        self.calls.append((d, expiration, right, strike))
        if d in self.fail_once:
            self.fail_once.discard(d)
            raise RuntimeError('boom')
        if d in self.holidays:
            raise RuntimeError('NoDataFoundError No data found for request')
        if expiration == '*' and d in self.large_days:
            raise RuntimeError('LARGE_REQUEST: the request asking for too much data')
        for cd, ce, cr, ck in self.corrupt:
            if cd == d and expiration in ('*', ce) and right in ('both', cr) and strike in ('*', f'{ck:.3f}'):
                raise CORRUPT

    def option_history_quote(self, symbol, expiration, date, interval, start_time, end_time, right, strike, max_dte,
                             strike_range):
        self._check(date, expiration, right, strike)
        df = quotes(date)
        if expiration != '*':
            df = df.filter(pl.col('expiration') == str(expiration))
        if right != 'both':
            df = df.filter(pl.col('right') == right.upper())
        if strike != '*':
            df = df.filter(pl.col('strike') == float(strike))
        self.responses.append(df)
        return df

    def option_list_strikes(self, symbol, expiration):
        return pl.DataFrame({'symbol': ['SPY', 'SPY'], 'strike': [500.0, 499.0]})

    def option_at_time_quote(self, symbol, start_date, end_date, time_of_day, expiration, right, strike, max_dte,
                             strike_range):
        assert start_date == end_date
        self._check(start_date, expiration, right, strike)
        h, m = int(time_of_day[:2]), int(time_of_day[3:5])
        df = quotes(start_date, minutes=((h, m),))
        self.responses.append(df)
        return df

    def option_history_open_interest(self, symbol, expiration, start_date, end_date, right, max_dte):
        self.calls.append((start_date, end_date))
        days = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
        df = pl.DataFrame({'symbol': 'SPY', 'expiration': [str(d + timedelta(days=3)) for d in days], 'strike': 500.0,
                           'right': 'PUT', 'timestamp': [datetime(d.year, d.month, d.day, 6, 30) for d in days],
                           'open_interest': 10}).with_columns(
            pl.col('timestamp').dt.replace_time_zone(NY).dt.cast_time_unit('ms'))
        self.responses.append(df)
        return df

    def option_list_expirations(self, symbol):
        start = date(2024, 1, 1)
        return pl.DataFrame({'symbol': 'SPY', 'expiration': [str(start + timedelta(days=i)) for i in range(60)]})


def child_client():
    """spawn 子进程按名字导入本模块取假客户端（client_factory 必须可 pickle）。"""
    return Client(holidays={date(2024, 1, 15)})


class SlowClient(Client):
    """每次请求记 (时刻, start / end)，用来量跨进程的在途峰值。每个进程写自己的 <THETADL_TEST_TRACE>.<pid>：
    Windows 上多个进程追加同一个文件不是原子的，会丢行（丢一个 end，峰值就多算 1，main 上 20 次挂 12 次）。"""

    def option_history_quote(self, **kwargs):
        import os
        import time as clock
        path = f"{os.environ['THETADL_TEST_TRACE']}.{os.getpid()}"
        with open(path, 'a') as f:
            f.write(f'{clock.perf_counter_ns()} start\n')
        clock.sleep(0.15)
        with open(path, 'a') as f:
            f.write(f'{clock.perf_counter_ns()} end\n')
        return super().option_history_quote(**kwargs)


def slow_client():
    return SlowClient()


def denied_client():
    client = Client()
    client.option_history_quote = lambda **_: (_ for _ in ()).throw(RuntimeError('PERMISSION_DENIED'))
    return client


class IntradayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, value in (('REQUEST_LOCK', self.root / 'request.lock'), ('OVERSUB', 1),
                              ('SingleSession', lambda cache=self.root, s=T.SingleSession: s(cache))):
            p = patch.object(T, target, value)
            p.start()
            self.addCleanup(p.stop)

    def dl(self, client, **kwargs):
        return T.Downloader(client, rpm=0, log=lambda _: None, slots=1, **kwargs)

    def plan(self, endpoint, params, a=date(2024, 1, 1), b=date(2024, 1, 31)):
        return T.plan_series(endpoint, ['SPY'], a, b, 'month', params, self.root, date(2020, 1, 1))

    def job(self, endpoint, params, b, sym='SPY', a=date(2024, 1, 1), root=None):
        """月内几天的块（plan_series 对 hive 端点只出整月；这里直接建，测下载器本身，少下几十天），放在 a 所在月分区。"""
        name = f"{sym}_{T._intraday_kind(endpoint, params)}_dte{params['max_dte']}_{T._tag(a, b, 'month', False)}.parquet"
        return T.Job(endpoint, sym, a, b, T._folder(endpoint, params, root or self.root, sym, a) / name, params)

    def test_names_round_trip(self):
        cases = [('option-quote', QUOTE, 'SPY_quote_1m_0930-1600_dte7_202401.parquet'),
                 ('option-quote', {**QUOTE, 'start': '1500', 'strike_range': 30, 'right': 'put'},
                  'SPY_quote_1m_1500-1600_sr30_put_dte7_202401.parquet'),
                 ('option-at-time', {'max_dte': 10, 'time': '1550'}, 'SPY_at1550_dte10_202401.parquet'),
                 ('option-oi', {'max_dte': 50}, 'SPY_oi_dte50_202401.parquet')]
        for endpoint, params, name in cases:
            with self.subTest(name=name):
                job = self.plan(endpoint, params)[0]
                self.assertEqual(job.path.name, name)
                parsed = T._parse_name('SPY', job.path.stem)
                self.assertEqual(parsed[0], endpoint)
                self.assertEqual(T._norm(parsed[1]), T._norm(params))
                self.assertEqual(parsed[2], (date(2024, 1, 1), date(2024, 1, 31)))
                self.assertTrue(T._superset(parsed[0], parsed[1], job))
        # 旧 EOD 名字解析不受影响
        self.assertEqual(T._parse_name('SPY', 'SPY_eod_dte7_202401')[0], 'option-eod')

    def test_quote_month_is_daily_responses_concatenated_exactly(self):
        client = Client(holidays={date(2024, 1, 15)})
        job = self.plan('option-quote', QUOTE)[0]
        stats = self.dl(client).run([job])
        self.assertEqual(stats['fail'], [])
        weekdays = [d for d in (date(2024, 1, 1) + timedelta(days=i) for i in range(31)) if d.weekday() < 5]
        self.assertEqual([c[0] for c in client.calls], weekdays)            # 周末不请求，节假日请求一次
        self.assertEqual(stats['skipped'], 31 - len(weekdays))
        assert_frame_equal(pl.read_parquet(job.out), pl.concat(client.responses), check_exact=True)
        meta = pq.ParquetFile(job.out).metadata                              # 落盘一律 zstd
        self.assertEqual({meta.row_group(0).column(i).compression for i in range(meta.num_columns)}, {'ZSTD'})
        self.assertFalse(job.partdir.exists())
        self.assertTrue(job.done())
        n = len(client.calls)
        self.assertEqual(self.dl(client).run([job])['cached'], 1)
        self.assertEqual(len(client.calls), n)

    def test_failed_day_keeps_parts_and_resume_requests_only_missing_days(self):
        client = Client(fail_once={date(2024, 1, 10)})
        job = self.plan('option-quote', QUOTE)[0]
        first = self.dl(client, retries=0).run([job])
        self.assertEqual(len(first['fail']), 1)
        self.assertFalse(job.done())
        before = len(client.calls)
        second = self.dl(client).run([job])
        self.assertEqual(second['fail'], [])
        self.assertEqual([c[0] for c in client.calls[before:]][0], date(2024, 1, 10))
        self.assertEqual(second['resumed_parts'], 9)     # 1/1..1/9：七个工作日的数据分片 + 两个周末的 nodata 分片
        days = pl.read_parquet(job.out)['timestamp'].dt.date().unique().sort().to_list()
        self.assertEqual(len(days), 23)

    def test_large_single_day_splits_by_expiration(self):
        client = Client(large_days={date(2024, 1, 2)})
        job = self.job('option-quote', QUOTE, date(2024, 1, 2))
        self.assertEqual(self.dl(client).run([job])['fail'], [])
        exps = [c[1] for c in client.calls if c[0] == date(2024, 1, 2) and c[1] != '*']
        self.assertEqual(exps, [date(2024, 1, 2) + timedelta(days=i) for i in range(8)])   # d..d+max_dte
        out = pl.read_parquet(job.out)
        split = out.filter(pl.col('timestamp').dt.date() == date(2024, 1, 2))
        self.assertEqual(split['expiration'].unique().to_list(), ['2024-01-04'])     # 9 天后的到期日超出 max_dte=7
        assert_frame_equal(out, pl.concat(client.responses), check_exact=True)

    def test_corrupt_slice_is_isolated_down_to_the_strike_and_recorded(self):
        bad = (date(2024, 1, 2), date(2024, 1, 4), 'call', 500.0)
        client = Client(corrupt={bad})
        job = self.job('option-quote', QUOTE, date(2024, 1, 3))
        stats = self.dl(client).run([job])
        self.assertEqual(stats['fail'], [])
        self.assertEqual(stats['retries'], 0)                         # 损坏不是瞬时错误，不重试
        out = pl.read_parquet(job.out)
        day = out.filter(pl.col('timestamp').dt.date() == date(2024, 1, 2))
        self.assertEqual(day.filter(pl.col('right') == 'CALL', pl.col('expiration') == '2024-01-04').height, 0)
        self.assertEqual(day.filter(pl.col('right') == 'PUT', pl.col('expiration') == '2024-01-04').height, 4)
        self.assertEqual(out.filter(pl.col('timestamp').dt.date() != date(2024, 1, 2)).height, 2 * 16)
        gaps = json.loads(job.path.with_suffix('.gaps.json').read_text())['gaps']
        self.assertEqual([(g['date'], g['expiration'], g['right'], g['strike']) for g in gaps],
                         [('2024-01-02', '2024-01-04', 'call', 500.0)])
        self.assertFalse(job.partdir.exists())
        assert_frame_equal(out, pl.concat(client.responses), check_exact=True)
        # 服务端另一种损坏报法（实测 RUTW 2022-08-01）也按损坏处理
        self.assertEqual(T._kind(RuntimeError('StatusCode.INVALID_ARGUMENT Wrong number of data fields, expecting 11, got 6')),
                         'corrupt')

    def test_daily_months_download_in_spawned_processes(self):
        jobs = self.plan('option-quote', QUOTE, b=date(2024, 2, 29))
        stats = T.Downloader(Client(), rpm=0, log=lambda _: None, slots=2, client_factory=child_client).run(jobs)
        self.assertEqual(stats['fail'], [])
        self.assertEqual(stats['requests'], 23 + 21)                       # 子进程的计数汇总回父进程
        expected = pl.concat([quotes(d) for d in (date(2024, 1, 1) + timedelta(days=i) for i in range(60))
                              if d.weekday() < 5 and d != date(2024, 1, 15)])
        got = pl.concat([pl.read_parquet(j.out) for j in jobs])
        assert_frame_equal(got, expected, check_exact=True)
        self.assertTrue(all(j.done() for j in jobs))

    def test_child_processes_fill_both_slots(self):
        trace = self.root / 'trace.txt'
        jobs = [self.job('option-quote', QUOTE, date(2024, 1, 5), sym) for sym in ('SPY', 'QQQ')]
        with patch.dict('os.environ', {'THETADL_TEST_TRACE': str(trace)}):
            stats = T.Downloader(Client(), rpm=0, log=lambda _: None, slots=2, client_factory=slow_client).run(jobs)
        self.assertEqual(stats['fail'], [])
        events = sorted((int(ns), kind == 'start') for f in self.root.glob('trace.txt.*')
                        for ns, kind in (line.split() for line in f.read_text().splitlines()))
        active = peak = 0
        for _, start in events:                                       # 同一时刻先算 end（False 排在前）
            active += 1 if start else -1
            peak = max(peak, active)
        self.assertEqual(peak, 2)

    def test_single_month_days_fill_both_slots(self):
        """批尾只剩一个月块时，它的日子也分给两个子进程，不空一个槽。"""
        trace = self.root / 'trace.txt'
        job = self.job('option-quote', QUOTE, date(2024, 1, 5))
        with patch.dict('os.environ', {'THETADL_TEST_TRACE': str(trace)}):
            stats = T.Downloader(Client(), rpm=0, log=lambda _: None, slots=2, client_factory=slow_client).run([job])
        self.assertEqual(stats['fail'], [])
        self.assertEqual(len(list(self.root.glob('trace.txt.*'))), 2)              # 两个子进程都发过请求
        self.assertEqual(pl.read_parquet(job.out)['timestamp'].dt.date().unique().sort().to_list(),
                         [date(2024, 1, d) for d in range(1, 6)])

    def test_invalid_session_is_retried_then_stops_queue(self):
        client = Client()
        client.option_history_quote = lambda **_: (_ for _ in ()).throw(
            RuntimeError('StatusCode.UNAUTHENTICATED Invalid session ID. This can occur if more than one terminal'))
        jobs = self.plan('option-quote', QUOTE, b=date(2024, 3, 31))
        with patch.object(T.time, 'sleep') as sleep:
            stats = self.dl(client, retries=2).run(jobs)
        self.assertEqual(stats['retries'], 2)
        self.assertEqual({c.args[0] for c in sleep.call_args_list}, {T.SESSION_PAUSE})   # 不走指数退避
        self.assertEqual((len(stats['fail']), stats['stopped']), (1, 2))

    def test_denied_in_child_process_stops_queue(self):
        jobs = self.plan('option-quote', QUOTE, b=date(2024, 4, 30))
        stats = T.Downloader(Client(), rpm=0, log=lambda _: None, slots=2, client_factory=denied_client).run(jobs)
        self.assertTrue(all('PERMISSION_DENIED' in f[3] for f in stats['fail']))
        self.assertEqual(stats['stopped'] + len(stats['fail']), 4)
        self.assertGreaterEqual(stats['stopped'], 2)

    def test_holiday_only_month_writes_nodata(self):
        client = Client(holidays={date(2024, 1, 1)})
        job = self.job('option-quote', QUOTE, date(2024, 1, 1))
        self.dl(client).run([job])
        self.assertTrue(job.nodata.exists() and not job.path.exists() and job.done())

    def test_at_time_and_oi_preserve_raw(self):
        for endpoint, params in (('option-at-time', {'max_dte': 7, 'time': '1550'}), ('option-oi', {'max_dte': 7})):
            with self.subTest(endpoint=endpoint):
                client = Client()
                job = self.job(endpoint, params, date(2024, 1, 5))
                self.assertEqual(self.dl(client).run([job])['fail'], [])
                assert_frame_equal(pl.read_parquet(job.out), pl.concat(client.responses), check_exact=True)
        self.assertEqual(len(client.calls), 1)        # OI 一个月一次请求

    def test_research_view_and_superset_reads(self):
        client = Client()
        job = self.job('option-quote', QUOTE, date(2024, 1, 5))
        self.dl(client).run([job])
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')):
            tail = T.load_range('option-quote', 'SPY', date(2024, 1, 2), date(2024, 1, 3),
                                {**QUOTE, 'max_dte': 3, 'start': '1500', 'right': 'put'}, cache=self.root, download=False)
            raw = T.load_range('option-quote', 'SPY', date(2024, 1, 2), date(2024, 1, 2), QUOTE,
                               cache=self.root, download=False, raw=True)
        self.assertEqual(dict(tail.schema), T.SCHEMAS['option-quote'])
        self.assertEqual(sorted(tail['minute'].unique()), [time(15, 50), time(16, 0)])
        self.assertEqual(tail['right'].unique().to_list(), ['P'])
        self.assertTrue(((tail['expiration'] - tail['date']).dt.total_days() <= 3).all())
        self.assertEqual(raw.columns, quotes(date(2024, 1, 2)).columns)
        self.assertEqual(raw.height, quotes(date(2024, 1, 2)).filter(pl.col('expiration') == '2024-01-04').height)
        # 时间窗更宽、interval 不同、行权价段不同都不能复用
        for other in ({**QUOTE, 'start': '0900'}, {**QUOTE, 'interval': '5m'}, {**QUOTE, 'strike_range': 30}):
            self.assertFalse(T._superset('option-quote', QUOTE, T.Job('option-quote', 'SPY', job.a, job.b,
                                                                      job.path, other)))

    def test_plan_cli_estimates_and_validates(self):
        args = ['option-quote', 'SPY:10', '--tier', 'value', '--start', '2024-01-01', '--end', '2024-02-29',
                '--cache', str(self.root), '--plan', '--newest-first']
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(T.main(args), 0)
        text = out.getvalue()
        self.assertIn('请求 44 次', text)                                    # 2024 年 1–2 月 44 个工作日，逐日一次
        self.assertLess(text.index('SPY_quote_1m_0930-1600_dte10_202402'), text.index('SPY_quote_1m_0930-1600_dte10_202401'))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            T.main(['option-at-time', 'SPY:10', '--times', '1550', '1600', '--tier', 'value', '--start', '2024-01-01',
                    '--end', '2024-01-31', '--cache', str(self.root), '--plan'])
        self.assertIn('SPY_at1550_dte10_202401', out.getvalue())
        self.assertIn('SPY_at1600_dte10_202401', out.getvalue())
        bad = (['option-quote', 'SPY'], ['option-quote', 'SPY:10', '--window', '1600-0930'],
               ['option-at-time', 'SPY:10'], ['option-quote', 'SPY:10', '--chunk', 'week'],
               ['option-oi', 'SPY:10', '--strike-range', '5'], ['option-eod', ':50'])
        for argv in bad:
            with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                T.main(argv + ['--cache', str(self.root), '--plan'])

    def test_hive_endpoints_default_to_extra_partitions(self):
        """不给 cache 时 hive 端点读写 data/extra（EXTRA）的月分区；给了别的根就只看那个根。"""
        extra = self.root / 'extra'
        with patch.object(T, 'EXTRA', extra):
            job = T.plan_series('option-oi', ['SPY'], date(2024, 1, 1), date(2024, 1, 31), 'month', {'max_dte': 7},
                                first=date(2020, 1, 1))[0]
            self.assertEqual(job.path, extra / 'option_oi' / 'underlying=SPY' / 'year=2024' / 'month=01' / 'SPY_oi_dte7_202401.parquet')
            self.dl(Client()).run([job])
            got = T.load_range('option-oi', 'SPY', date(2024, 1, 1), date(2024, 1, 5), {'max_dte': 7}, download=False)
            self.assertEqual(got.height, 5)
            self.assertEqual(T.load_cached('option-oi', 'SPY', {'max_dte': 7}, date(2024, 1, 2), date(2024, 1, 2)).height, 1)
            with self.assertRaises(FileNotFoundError):
                T.load_range('option-oi', 'SPY', date(2024, 1, 1), date(2024, 1, 5), {'max_dte': 7},
                             cache=self.root / 'other', download=False)
            self.assertEqual(T.plan_series('option-at-time', ['SPY'], date(2024, 1, 1), date(2024, 1, 31), 'month',
                                           {'max_dte': 7, 'time': '1550'}, first=date(2020, 1, 1))[0].path.parent,
                             T.CACHE / 'SPY')                                  # hive 外的端点仍在 data/theta/raw/<SYM>/

if __name__ == '__main__':
    unittest.main()
