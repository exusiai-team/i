"""下载器离线验收：请求槽、停队列、续传、整月 hive、load_range。python -B -m unittest discover -s IB2/test -p 'test_thetadl*.py' -v"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T
from test_thetadl import Fake, _raw


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        session = T.SingleSession
        p = patch.object(T, 'SingleSession', lambda cache=self.root: session(cache))
        p.start()
        self.addCleanup(p.stop)
        # 停队列、学块长这些用例按"执行者数 = 槽数"数请求；多出的执行者另由 test_oversubscribed_executors_never_exceed_slots 测
        p = patch.object(T, 'OVERSUB', 1)
        p.start()
        self.addCleanup(p.stop)

    def job(self, a=date(2024, 1, 1), b=date(2024, 1, 8), name='chunk'):
        return T.Job('option-eod', 'QQQ', a, b, self.root / f'{name}.parquet', {'max_dte': 7})

    def dl(self, client=None, **kwargs):
        kwargs.setdefault('slots', 1)      # 与 THETADATA_TIER 无关的单槽基线
        return T.Downloader(client or Fake(), log=lambda _: None, **kwargs)

    def test_in_flight_requests_bounded_by_executors(self):
        # thetadl 不再自设请求槽（在途上限由 thetadatadx 的请求信号量 = 槽数保证，Fake 没有这层）：
        # thetadl 自己只保证同时发出的请求不超过执行者数 = 槽数 × OVERSUB
        for oversub in (1, 2):
            with self.subTest(oversub=oversub):
                state = {'active': 0, 'peak': 0}
                guard = threading.Lock()
                class Client(Fake):
                    def option_history_eod(inner, *args, **kwargs):
                        with guard:
                            state['active'] += 1
                            state['peak'] = max(state['peak'], state['active'])
                        try:
                            time.sleep(0.05)
                            return super().option_history_eod(*args, **kwargs)
                        finally:
                            with guard:
                                state['active'] -= 1
                jobs = [self.job(name=f'n{oversub}_{i}') for i in range(12)]
                with patch.object(T, 'OVERSUB', oversub):
                    result = self.dl(Client(), slots=2).run(jobs, workers=8)
                self.assertEqual(state['peak'], 2 * oversub)
                self.assertEqual((result['ok'], result['requests']), (12, 12))
                self.assertTrue(all(j.done() for j in jobs))

    def test_writers_compress_in_parallel_up_to_limit(self):
        # zstd 19 写盘是 CPU 活：writers 个线程并行写，默认 = 槽数且不超过 workers；writers=1 回到严格串行
        store = T._store
        for slots, workers, writers, expect in ((2, 4, 1, 1), (2, 4, 2, 2), (2, 4, None, 2), (4, 2, None, 2)):
            with self.subTest(slots=slots, workers=workers, writers=writers):
                state = {'active': 0, 'peak': 0}
                guard = threading.Lock()
                def slow_store(job, df):
                    with guard:
                        state['active'] += 1
                        state['peak'] = max(state['peak'], state['active'])
                    try:
                        time.sleep(0.05)
                        return store(job, df)
                    finally:
                        with guard:
                            state['active'] -= 1
                jobs = [self.job(name=f'w{slots}{workers}{writers}_{i}') for i in range(10)]
                with patch.object(T, '_store', slow_store):
                    result = self.dl(slots=slots).run(jobs, workers=workers, writers=writers)
                self.assertEqual(state['peak'], expect)
                self.assertEqual((result['ok'], result['fail']), (10, []))
                self.assertTrue(all(j.done() for j in jobs))

    def test_writers_below_one_is_rejected(self):
        with self.assertRaises(ValueError):
            self.dl().run([self.job()], workers=2, writers=0)

    def test_tier_sets_first_day_slots_and_checks_account(self):
        jobs = T.plan_series('option-eod', ['QQQ'], date(2019, 1, 1), date(2020, 2, 29),
                             {'max_dte': 7}, self.root, T.TIERS['value'][1])
        self.assertEqual([j.path.name for j in jobs], ['QQQ_eod_dte7_202001.parquet', 'QQQ_eod_dte7_202002.parquet'])
        self.assertIs(T.check_tier(types.SimpleNamespace(options_subscription=1), 'value').options_subscription, 1)
        with self.assertRaises(SystemExit):
            T.check_tier(types.SimpleNamespace(options_subscription=0), 'value')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            T.main(['option-eod', 'QQQ', '--max-dte', '7', '--tier', 'value', '--end', '2020-01-31',
                    '--cache', str(self.root), '--plan'])
        self.assertIn('订阅档 value（起点 2020-01-01），网络并发=2', out.getvalue())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            T.main(['option-eod', 'QQQ', '--tier', 'value', '--slots', '3', '--cache', str(self.root), '--plan'])

    def test_successful_split_parts_survive_failure(self):
        class Client(Fake):
            def option_history_eod(inner, *args, **kwargs):
                if kwargs['start_date'] == date(2024, 1, 3) and kwargs['end_date'] == date(2024, 1, 4):
                    raise RuntimeError('interrupted')
                return super().option_history_eod(*args, **kwargs)
        job = self.job()
        result = self.dl(Client(max_days=1), retries=0).run([job])
        self.assertEqual(len(result['fail']), 1)
        self.assertFalse(job.done())
        self.assertTrue(list(job.partdir.glob('*.parquet')))
        fake = Fake(max_days=1)
        result = self.dl(fake).run([job])
        self.assertGreaterEqual(result['resumed_parts'], 1)
        self.assertNotIn((job.sym, date(2024, 1, 1), date(2024, 1, 2), 7, None), fake.calls)
        self.assertEqual(pl.read_parquet(job.out).height, 8)
        self.assertFalse(job.partdir.exists())

    def test_failed_cache_write_keeps_previous_data(self):
        job = self.job()
        _raw(job.a, job.a).write_parquet(job.out)               # 已缓存的原始块：只有 1 行
        with patch.object(pl.DataFrame, 'write_parquet', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.dl().run_job(job)                          # run() 会因已缓存而跳过，直接跑这个任务
        self.assertEqual(pl.read_parquet(job.out).height, 1)
        self.assertFalse(job.out.with_suffix('.tmp').exists())

    def test_permission_denied_stops_queue_without_nodata(self):
        fake = Fake()
        fake.option_history_eod = lambda **_: (_ for _ in ()).throw(RuntimeError('PERMISSION_DENIED'))
        jobs = [self.job(name=f'p{i}') for i in range(5)]
        result = self.dl(fake).run(jobs, workers=8)
        self.assertEqual(result['requests'], 1)
        self.assertEqual(result['stopped'], 4)
        self.assertFalse(any(j.nodata.exists() for j in jobs))

    def test_retry_after_is_honoured(self):
        class Error(Exception):
            response = types.SimpleNamespace(status_code=429, headers={'Retry-After': '9'})
        fake = Fake()
        original_call = fake.option_history_eod
        calls = [0]
        def call(**kwargs):
            calls[0] += 1
            if calls[0] == 1:
                raise Error('busy')
            return original_call(**kwargs)
        fake.option_history_eod = call
        with patch.object(T.time, 'sleep') as sleep:
            result = self.dl(fake).run([self.job()])
        self.assertEqual(result['retries'], 1)
        sleep.assert_any_call(9.0)

    def test_corrupt_full_cache_is_not_trusted(self):
        job = self.job()
        job.path.write_bytes(b'not a parquet file' * 3)
        self.assertFalse(job.done())
        self.dl().run([job])
        self.assertTrue(job.done())

    def test_duplicates_are_not_downloaded_twice(self):
        job = self.job()
        result = self.dl().run([job, job], workers=8)
        self.assertEqual(result['requests'], 1)
        self.assertEqual(result['ok'], 1)

    def test_conflicting_outputs_are_rejected(self):
        with self.assertRaises(ValueError):
            self.dl().run([self.job(), self.job(b=date(2024, 1, 9))])

    def test_plan_and_cached_run_do_not_authenticate(self):
        args = ['option-eod', 'QQQ', '--start', '2024-01-01', '--end', '2024-01-08', '--max-dte', '7',
                '--cache', str(self.root)]
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected authentication')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(T.main(args + ['--plan']), 0)
            jobs = T.plan_series('option-eod', ['QQQ'], date(2024, 1, 1), date(2024, 1, 8),
                                 {'max_dte': 7, 'strike_range': None, 'right': 'both'}, self.root)
            self.dl().run(jobs)
            self.assertEqual(T.main(args), 0)

    def test_cli_cache_does_not_change_session_lock(self):
        args = ['option-eod', 'QQQ', '--start', '2024-01-01', '--end', '2024-01-31', '--cache', str(self.root)]
        with patch.object(T, 'SingleSession') as session, patch.object(T, 'make_client', return_value=Fake()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(T.main(args), 0)
        session.assert_called_once_with()

    def test_option_eod_is_monthly_in_hive(self):
        """按自然月、只下整月，写进 option_eod/underlying=/year=；读 3/5..3/31 也整月请求，之后离线可读。"""
        params = {'max_dte': 7}
        jobs = T.plan_series('option-eod', ['QQQ'], date(2024, 1, 15), date(2024, 3, 20), params, self.root)
        self.assertEqual([j.path.relative_to(self.root).as_posix() for j in jobs],
                         ['option_eod/underlying=QQQ/year=2024/QQQ_eod_dte7_202401.parquet',
                          'option_eod/underlying=QQQ/year=2024/QQQ_eod_dte7_202402.parquet'])
        fake = Fake()
        with patch.object(T, 'make_client', return_value=fake):
            self.assertEqual(T.load_range('option-eod', 'QQQ', date(2024, 3, 5), date(2024, 3, 31), params,
                                          cache=self.root).height, 27)
        self.assertEqual([c[1:3] for c in fake.calls], [(date(2024, 3, 1), date(2024, 3, 31))])
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')):
            self.assertEqual(T.load_range('option-eod', 'QQQ', date(2024, 3, 1), date(2024, 3, 10), params,
                                          cache=self.root).height, 10)
        self.assertEqual(T.hive.scan('option_eod', 'QQQ', root=self.root).collect().height, 31)

    def test_option_eod_months_merge_into_one_range_file_and_second_run_is_offline(self):
        """连续两个月下完，年目录里只剩一个区间文件（行 = 逐月下载按月拼）；再跑一遍 Job.done() 认区间覆盖，不发请求。"""
        params = {'max_dte': 7}
        jobs = T.plan_series('option-eod', ['QQQ'], date(2024, 1, 1), date(2024, 2, 29), params, self.root)
        self.assertEqual(len(jobs), 2)
        self.assertFalse(any(j.done() for j in jobs))
        fake = Fake()
        stats = self.dl(fake).run(jobs)
        self.assertEqual((stats['ok'], stats['fail']), (2, []))
        yd = jobs[0].path.parent
        self.assertEqual(sorted(p.name for p in yd.iterdir()), ['QQQ_eod_dte7_202401-202402.parquet'])
        want = pl.concat([_raw(date(2024, 1, 1), date(2024, 1, 31)), _raw(date(2024, 2, 1), date(2024, 2, 29))])
        self.assertTrue(pl.read_parquet(yd / 'QQQ_eod_dte7_202401-202402.parquet').equals(want))
        self.assertTrue(all(j.done() for j in jobs))
        calls = len(fake.calls)
        stats = self.dl(fake).run(jobs)
        self.assertEqual((len(fake.calls), stats['ok']), (calls, 0))
        self.assertEqual(sorted(p.name for p in yd.iterdir()), ['QQQ_eod_dte7_202401-202402.parquet'])

    def test_load_range_empty_ranges_do_not_authenticate(self):
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')), \
                patch.object(T, 'FIRST', T.TIERS['free'][1]):
            before = T.load_range('option-eod', 'QQQ', date(2020, 1, 1), date(2020, 12, 31), {'max_dte': 7}, cache=self.root)
            future = T.load_range('put-eod', 'QQQ', T.last_complete_day() + timedelta(days=1), date(2100, 1, 1),
                                  {'max_dte': 7}, cache=self.root)
        self.assertEqual(dict(before.schema), T.SCHEMAS['option-eod'])
        self.assertTrue(before.is_empty() and future.is_empty())

    def test_load_range_raises_instead_of_returning_partial_data(self):
        fake = Fake()
        fake.option_history_eod = lambda **_: (_ for _ in ()).throw(RuntimeError('PERMISSION_DENIED'))
        with patch.object(T, 'make_client', return_value=fake), self.assertRaises(RuntimeError):
            T.load_range('put-eod', 'QQQ', date(2024, 1, 1), date(2024, 1, 31), {'max_dte': 7}, cache=self.root)

if __name__ == '__main__':
    unittest.main(verbosity=2)
