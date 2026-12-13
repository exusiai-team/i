"""盘中端点（option-oi / option-at-time / option-quote）离线验收：原样落盘、逐日分片续传、文件名往返、
.nodata、按到期日拆分、读取视图与超集复用。python -B -m unittest IB2/test/test_thetadl_intraday.py"""
import json
import sys
import tempfile
import threading
import time as clock
import unittest
from datetime import date, time, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl
import pyarrow.parquet as pq
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import thetadl as T  # noqa: E402

QUOTE = {'max_dte': 7, 'interval': '1m', 'start': '0930', 'end': '1600'}


def ymd(d) -> int:
    """date 或 'YYYY-MM-DD' → YYYYMMDD 整数（原生格式的 date / expiration）。"""
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return d.year * 10000 + d.month * 100 + d.day


def quotes(d: date, minutes=((9, 30), (9, 31), (15, 50), (16, 0)), expirations=None) -> pl.DataFrame:
    """仿 thetadatadx 原生格式的 1 分钟报价：date + ms_of_day、整数 expiration、right 'P' / 'C'；
    9:30 那行 bid 为 0（买一侧还没有报价），供应商列原样保留。"""
    expirations = expirations or [d + timedelta(days=2), d + timedelta(days=9)]
    rows = []
    for e in expirations:
        for right in ('P', 'C'):
            for h, m in minutes:
                rows.append({'symbol': 'SPY', 'ms_of_day': (h * 60 + m) * 60_000, 'bid_size': 3, 'bid_exchange': 42,
                             'bid': 0.0 if (h, m) == (9, 30) else 1.0, 'bid_condition': 50, 'ask_size': 4,
                             'ask_exchange': 5, 'ask': 1.1, 'ask_condition': 50, 'date': ymd(d), 'expiration': ymd(e),
                             'strike': 500.0, 'right': right})
    return pl.DataFrame(rows, schema_overrides={c: pl.Int32 for c in ('ms_of_day', 'date', 'expiration')})


def days_of(df: pl.DataFrame) -> pl.Series:
    return df['date'].cast(pl.String).str.to_date('%Y%m%d')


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
            df = df.filter(pl.col('expiration') == ymd(str(expiration)))
        if right != 'both':
            df = df.filter(pl.col('right') == right[0].upper())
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
        df = pl.DataFrame({'symbol': 'SPY', 'ms_of_day': 23_400_000, 'open_interest': 10,
                           'date': [ymd(d) for d in days], 'expiration': [ymd(d + timedelta(days=3)) for d in days],
                           'strike': 500.0, 'right': 'P'},
                          schema_overrides={c: pl.Int32 for c in ('ms_of_day', 'date', 'expiration')})
        self.responses.append(df)
        return df

    def option_history_greeks_eod(self, symbol, expiration, start_date, end_date, right, strike, max_dte,
                                  strike_range):
        assert start_date == end_date
        d = start_date
        self._check(d, expiration, right, strike)
        rows = [{'symbol': 'SPY', 'ms_of_day': 61_200_000, 'open': 1.0, 'high': 1.2, 'low': 0.9, 'close': 1.1,
                 'volume': 7, 'count': 3, 'bid_size': 3, 'bid_exchange': 42, 'bid': 1.05, 'bid_condition': 50,
                 'ask_size': 4, 'ask_exchange': 5, 'ask': 1.15, 'ask_condition': 50, 'delta': -0.4, 'theta': -0.1,
                 'vega': 0.2, 'rho': -0.05, 'epsilon': 0.0, 'lambda': -9.0, 'gamma': 0.03, 'vanna': 0.0, 'charm': 0.0,
                 'vomma': 0.0, 'veta': 0.0, 'vera': 0.0, 'speed': 0.0, 'zomma': 0.0, 'color': 0.0, 'ultima': 0.0,
                 'd1': 0.2, 'd2': 0.1, 'dual_delta': 0.0, 'dual_gamma': 0.0, 'implied_volatility': 0.18,
                 'iv_error': 0.0, 'underlying_ms_of_day': 57_600_000, 'underlying_price': 501.0, 'date': ymd(d),
                 'underlying_date': ymd(d), 'implied_vol_source': 'mid', 'expiration': ymd(e), 'strike': 500.0,
                 'right': r}
                for e in (d + timedelta(days=2), d + timedelta(days=30)) for r in ('P', 'C')
                if (max_dte is None or (e - d).days <= max_dte) and (expiration == '*' or ymd(str(expiration)) == ymd(e))
                and right in ('both', {'P': 'put', 'C': 'call'}[r])]
        df = pl.DataFrame(rows, schema_overrides={c: pl.Int32 for c in ('ms_of_day', 'date', 'expiration')})
        self.responses.append(df)
        return df

    def option_list_expirations(self, symbol):
        start = date(2024, 1, 1)
        return pl.DataFrame({'symbol': 'SPY', 'expiration': [str(start + timedelta(days=i)) for i in range(60)]})


class SlowClient(Client):
    """每次请求记在途数与发请求的线程，用来量在途峰值、看日子是否分到了多个线程。"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.guard, self.active, self.peak, self.threads = threading.Lock(), 0, 0, set()

    def option_history_quote(self, **kwargs):
        with self.guard:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.threads.add(threading.get_ident())
        try:
            clock.sleep(0.15)
            return super().option_history_quote(**kwargs)
        finally:
            with self.guard:
                self.active -= 1


class IntradayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, value in (('OVERSUB', 1), ('SingleSession', lambda cache=self.root, s=T.SingleSession: s(cache))):
            p = patch.object(T, target, value)
            p.start()
            self.addCleanup(p.stop)

    def dl(self, client, **kwargs):
        return T.Downloader(client, log=lambda _: None, slots=1, **kwargs)

    def plan(self, endpoint, params, a=date(2024, 1, 1), b=date(2024, 1, 31)):
        return T.plan_series(endpoint, ['SPY'], a, b, params, self.root, date(2020, 1, 1))

    def job(self, endpoint, params, b, sym='SPY', a=date(2024, 1, 1), root=None):
        """月内几天的块（plan_series 只出整月；这里直接建，测下载器本身，少下几十天），放在 a 所在月分区。
        文件名仍是 a 所在月的整月名，所以这类块只测下载与落盘，不要用读取侧（load_range 等）去读。"""
        return T.job_at(endpoint, sym, a, b, params, root or self.root)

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
        # EOD 名字用同一个解析器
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

    def test_greeks_eod_month_is_daily_full_chain_responses(self):
        """B10：Greeks EOD 每天一个 expiration='*' 请求（带 max_dte），月文件是逐日响应原样串接；大到被拒的那天按到期日拆。"""
        client = Client(holidays={date(2024, 1, 15)}, large_days={date(2024, 1, 10)})
        job = self.plan('option-greeks-eod', {'max_dte': 3650})[0]
        self.assertEqual(job.path.name, 'SPY_greekseod_dte3650_202401.parquet')
        self.assertEqual(job.path.parent.relative_to(self.root).as_posix(),
                         'option_greeks_eod/underlying=SPY/year=2024/month=01')
        stats = self.dl(client).run([job])
        self.assertEqual(stats['fail'], [])
        got = pl.read_parquet(job.out)
        self.assertEqual(got.columns, client.responses[0].columns)          # 供应商列原样保留
        assert_frame_equal(got.filter(pl.col('date') != 20240110),
                           pl.concat([r for r in client.responses if r.height and r['date'][0] != 20240110]), check_exact=True)
        self.assertEqual(got.filter(pl.col('date') == 20240110).height, 4)  # 拆成逐到期日后两个到期日都在
        self.assertEqual(sorted(days_of(got).unique().to_list())[:2], [date(2024, 1, 1), date(2024, 1, 2)])
        self.assertNotIn(date(2024, 1, 15), days_of(got).to_list())
        self.assertTrue(job.done())
        v = T.research_view(got, 'option-greeks-eod').row(0, named=True)
        self.assertEqual((v['date'], v['right'], v['gamma'], v['implied_vol'], v['underlying_price']),
                         (date(2024, 1, 1), 'C', 0.03, 0.18, 501.0))
        # 小 dte 的子集由它推出，不另下
        self.assertTrue(T._superset('option-greeks-eod', {'max_dte': 3650}, self.plan('option-greeks-eod', {'max_dte': 45})[0]))
        self.assertFalse(T._superset('option-greeks-eod', {'max_dte': 3650}, self.plan('option-eod', {'max_dte': 45})[0]))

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
        days = days_of(pl.read_parquet(job.out)).unique().sort().to_list()
        self.assertEqual(len(days), 23)

    def test_large_single_day_splits_by_expiration(self):
        client = Client(large_days={date(2024, 1, 2)})
        job = self.job('option-quote', QUOTE, date(2024, 1, 2))
        self.assertEqual(self.dl(client).run([job])['fail'], [])
        exps = [c[1] for c in client.calls if c[0] == date(2024, 1, 2) and c[1] != '*']
        self.assertEqual(exps, [date(2024, 1, 2) + timedelta(days=i) for i in range(8)])   # d..d+max_dte
        out = pl.read_parquet(job.out)
        split = out.filter(pl.col('date') == 20240102)
        self.assertEqual(split['expiration'].unique().to_list(), [20240104])         # 9 天后的到期日超出 max_dte=7
        assert_frame_equal(out, pl.concat(client.responses), check_exact=True)

    def test_corrupt_slice_is_isolated_down_to_the_strike_and_recorded(self):
        bad = (date(2024, 1, 2), date(2024, 1, 4), 'call', 500.0)
        client = Client(corrupt={bad})
        job = self.job('option-quote', QUOTE, date(2024, 1, 3))
        stats = self.dl(client).run([job])
        self.assertEqual(stats['fail'], [])
        self.assertEqual(stats['retries'], 0)                         # 损坏不是瞬时错误，不重试
        out = pl.read_parquet(job.out)
        day = out.filter(pl.col('date') == 20240102)
        self.assertEqual(day.filter(pl.col('right') == 'C', pl.col('expiration') == 20240104).height, 0)
        self.assertEqual(day.filter(pl.col('right') == 'P', pl.col('expiration') == 20240104).height, 4)
        self.assertEqual(out.filter(pl.col('date') != 20240102).height, 2 * 16)
        gaps = json.loads(job.path.with_suffix('.gaps.json').read_text())['gaps']
        self.assertEqual([(g['date'], g['expiration'], g['right'], g['strike']) for g in gaps],
                         [('2024-01-02', '2024-01-04', 'call', 500.0)])
        self.assertFalse(job.partdir.exists())
        assert_frame_equal(out, pl.concat(client.responses), check_exact=True)
        # 服务端另一种损坏报法（实测 RUTW 2022-08-01）也按损坏处理
        self.assertEqual(T._kind(RuntimeError('StatusCode.INVALID_ARGUMENT Wrong number of data fields, expecting 11, got 6')),
                         'corrupt')

    def test_daily_months_download_in_day_threads(self):
        jobs = self.plan('option-quote', QUOTE, b=date(2024, 2, 29))
        stats = T.Downloader(Client(holidays={date(2024, 1, 15)}), log=lambda _: None, slots=2).run(jobs)
        self.assertEqual(stats['fail'], [])
        self.assertEqual(stats['requests'], 23 + 21)
        expected = pl.concat([quotes(d) for d in (date(2024, 1, 1) + timedelta(days=i) for i in range(60))
                              if d.weekday() < 5 and d != date(2024, 1, 15)])
        got = pl.concat([pl.read_parquet(j.out) for j in jobs])
        assert_frame_equal(got, expected, check_exact=True)
        self.assertTrue(all(j.done() for j in jobs))

    def test_network_does_not_wait_for_compression(self):
        """盘中块分片落盘就去领下一块：workers=1、写盘（zstd 19）卡住时，网络照样把后面的块下完；放开后数据一致。"""
        jobs = [self.job('option-quote', QUOTE, date(2024, m, 3), a=date(2024, m, 1)) for m in (1, 2, 3)]
        days = [date(2024, m, d) for m in (1, 2, 3) for d in (1, 2, 3) if date(2024, m, d).weekday() < 5]
        client, gate, store, result = Client(), threading.Event(), T._store, {}
        def blocked_store(job, df):
            gate.wait(10)
            return store(job, df)
        with patch.object(T, '_store', blocked_store):
            runner = threading.Thread(target=lambda: result.update(self.dl(client).run(jobs, workers=1, writers=1)))
            runner.start()
            deadline = clock.monotonic() + 5
            while len(client.calls) < len(days) and clock.monotonic() < deadline:
                clock.sleep(0.01)
            fetched = sorted(c[0] for c in client.calls)
            gate.set()
            runner.join(10)
        self.assertEqual(fetched, days, '第一块还卡在写盘时，后面两块的日子必须已经下完')
        self.assertEqual((result['ok'], result['fail']), (3, []))
        for job in jobs:
            want = pl.concat([quotes(d) for d in days if d.month == job.a.month])
            assert_frame_equal(pl.read_parquet(job.out), want, check_exact=True)
            self.assertFalse(job.partdir.exists())

    def test_day_pool_takes_earlier_block_first(self):
        """DayPool 按块序号领取：唯一的工作线程被占住时先提交块 2、再提交块 1 的日子，放开后块 1 的日子全部先跑。"""
        pool, gate, order = T.DayPool(1), threading.Event(), []
        blocker = pool.submit(0, gate.wait, 5)
        late = [pool.submit(2, order.append, f'B{i}') for i in range(3)]
        early = [pool.submit(1, order.append, f'A{i}') for i in range(3)]
        dropped = pool.submit(3, order.append, 'C')
        self.assertTrue(dropped.cancel())                     # 没开始的可以取消
        gate.set()
        for f in [blocker, *late, *early]:
            f.result(5)
        pool.shutdown()
        self.assertEqual(order, ['A0', 'A1', 'A2', 'B0', 'B1', 'B2'])
        boom = T.DayPool(1)
        failed = boom.submit(0, lambda: 1 / 0)
        with self.assertRaises(ZeroDivisionError):
            failed.result(5)
        boom.shutdown()
        with self.assertRaises(RuntimeError):
            boom.submit(0, order.append, 'x')

    def test_run_logs_meter_diagnosis(self):
        """客户端带 tdxclient.Meter 时，run 每 DIAG_EVERY 秒打一行「诊断」，收尾打一行「全程诊断」，调用数与行数对得上。"""
        import tdxclient
        job = self.job('option-quote', QUOTE, date(2024, 1, 3))
        client, lines = Client(), []
        client.meter = tdxclient.Meter(1)
        plain = client.option_history_quote

        def metered(**kw):
            client.meter.enter()
            try:
                clock.sleep(0.05)
                df = plain(**kw)
                client.meter.add_rows(df.height)
                return df
            finally:
                client.meter.leave(True)
        client.option_history_quote = metered
        with patch.object(T, 'DIAG_EVERY', 0.02):
            stats = T.Downloader(client, log=lines.append, slots=1).run([job])
        self.assertEqual(stats['fail'], [])
        self.assertTrue(any(s.startswith('诊断 ') for s in lines), lines)
        total = [s for s in lines if s.startswith('全程诊断 ')]
        self.assertEqual(len(total), 1)
        self.assertIn(f'SDK 调用 {len(client.calls)} 次（失败 0）', total[0])

    def test_single_month_days_fill_both_slots(self):
        """批尾只剩一个月块时，它的日子也分给多个线程，两个槽都用上，在途不超过槽数。"""
        job = self.job('option-quote', QUOTE, date(2024, 1, 5))
        client = SlowClient()
        stats = T.Downloader(client, log=lambda _: None, slots=2).run([job])
        self.assertEqual(stats['fail'], [])
        self.assertEqual(client.peak, 2)
        self.assertGreaterEqual(len(client.threads), 2)
        self.assertEqual(days_of(pl.read_parquet(job.out)).unique().sort().to_list(),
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
        job = self.plan('option-quote', QUOTE)[0]          # 整月：读取侧只认整月文件名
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
        self.assertEqual(raw.height, quotes(date(2024, 1, 2)).filter(pl.col('expiration') == 20240104).height)
        # 时间窗更宽、interval 不同、行权价段不同都不能复用
        for other in ({**QUOTE, 'start': '0900'}, {**QUOTE, 'interval': '5m'}, {**QUOTE, 'strike_range': 30}):
            self.assertFalse(T._superset('option-quote', QUOTE, T.Job('option-quote', 'SPY', job.a, job.b,
                                                                      job.path, other)))

    def test_hive_endpoints_default_to_extra_partitions(self):
        """不给 cache 时读写 data/extra（EXTRA）的 hive 分区；给了别的根就只看那个根。"""
        extra = self.root / 'extra'
        with patch.object(T, 'EXTRA', extra):
            job = T.plan_series('option-oi', ['SPY'], date(2024, 1, 1), date(2024, 1, 31), {'max_dte': 7},
                                first=date(2020, 1, 1))[0]
            self.assertEqual(job.path, extra / 'option_oi' / 'underlying=SPY' / 'year=2024' / 'SPY_oi_dte7_202401.parquet')
            self.dl(Client()).run([job])
            got = T.load_range('option-oi', 'SPY', date(2024, 1, 1), date(2024, 1, 5), {'max_dte': 7}, download=False)
            self.assertEqual(got.height, 5)
            self.assertEqual(T.load_cached('option-oi', 'SPY', {'max_dte': 7}, date(2024, 1, 2), date(2024, 1, 2)).height, 1)
            with self.assertRaises(FileNotFoundError):
                T.load_range('option-oi', 'SPY', date(2024, 1, 1), date(2024, 1, 5), {'max_dte': 7},
                             cache=self.root / 'other', download=False)
            self.assertEqual(T.plan_series('option-at-time', ['SPY'], date(2024, 1, 1), date(2024, 1, 31),
                                           {'max_dte': 7, 'time': '1550'}, first=date(2020, 1, 1))[0].path.parent,
                             extra / 'option_at' / 'underlying=SPY' / 'year=2024' / 'month=01')


if __name__ == '__main__':
    unittest.main()
