"""FREE 下载器离线验收。python -B -m unittest discover -s IB2/test -p 'test_thetadl*.py' -v
性能样例只模拟请求/写盘延迟，不代表 ThetaData 实际加速倍数。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T
from test_thetadl import Fake, _raw
import test_thetadl as original


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(T, 'REQUEST_LOCK', self.root / 'request.lock')
        p.start()
        self.addCleanup(p.stop)
        session = T.SingleSession
        p = patch.object(T, 'SingleSession', lambda cache=self.root: session(cache))
        p.start()
        self.addCleanup(p.stop)
        # 停队列、学块长这些用例按"执行者数 = 槽数"数请求；多出的执行者另由 test_oversubscribed_executors_never_exceed_slots 测
        p = patch.object(T, 'OVERSUB', 1)
        p.start()
        self.addCleanup(p.stop)

    def job(self, a=date(2024, 1, 1), b=date(2024, 1, 8), partial=False, name='chunk'):
        return T.Job('option-eod', 'QQQ', a, b, self.root / f'{name}.parquet', {'max_dte': 7}, partial)

    def dl(self, client=None, **kwargs):
        kwargs.setdefault('slots', 1)      # 与 THETADATA_TIER 无关的单槽基线
        return T.Downloader(client or Fake(), rpm=0, log=lambda _: None, **kwargs)

    def test_existing_behaviour(self):
        for fn in (original.test_plan_names_compatible_with_data_py, original.test_quarter_split_retry_nodata,
                   original.test_nodata_marker, original.test_events, original.test_lock):
            with self.subTest(fn=fn.__name__), tempfile.TemporaryDirectory() as tmp:
                fn(Path(tmp))
        original.test_rate_limiter()

    def test_request_slot_serializes_threads_and_clients(self):
        state = {'active': 0, 'peak': 0}
        class Client(Fake):
            def option_history_eod(inner, *args, **kwargs):
                state['active'] += 1
                state['peak'] = max(state['peak'], state['active'])
                try:
                    time.sleep(0.02)
                    return super().option_history_eod(*args, **kwargs)
                finally:
                    state['active'] -= 1
        jobs = [self.job(name=f'j{i}') for i in range(8)]
        with ThreadPoolExecutor(8) as pool:
            results = [pool.submit(self.dl(Client()).run_job, j) for j in jobs]
            for result in results:
                result.result()
        self.assertEqual(state['peak'], 1)
        self.assertTrue(all(j.done() for j in jobs))

    def test_request_slot_serializes_processes(self):
        script = r'''import sys, time, os
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import thetadl as T
T.REQUEST_LOCK = Path(sys.argv[2])
for _ in range(3):
    with T.request_slot(0, 1):
        with open(sys.argv[3], 'a') as f:
            f.write(str(os.getpid()) + ':start\n'); f.flush()
            time.sleep(0.03)
            f.write(str(os.getpid()) + ':end\n'); f.flush()
'''
        trace = self.root / 'trace.txt'
        cmd = [sys.executable, '-B', '-c', script, str(T.HERE), str(T.REQUEST_LOCK), str(trace)]
        processes = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        try:
            for process in processes:
                out, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, out + err)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.communicate()
        events = trace.read_text().splitlines()
        self.assertEqual(len(events), 12)
        self.assertEqual(len({e.split(':')[0] for e in events}), 2)
        for i in range(0, len(events), 2):
            self.assertEqual(events[i].replace(':start', ':end'), events[i + 1])

    def test_two_slots_run_together_and_third_request_waits(self):
        inside, release, peak = [], threading.Event(), [0]
        guard = threading.Lock()
        def request():
            with T.request_slot(0, 2):
                with guard:
                    inside.append(1)
                    peak[0] = max(peak[0], len(inside))
                release.wait(5)
                with guard:
                    inside.pop()
        threads = [threading.Thread(target=request) for _ in range(3)]
        for t in threads:
            t.start()
        deadline = time.monotonic() + 5
        while len(inside) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)
        self.assertEqual(len(inside), 2, '前两个请求同时占槽，第三个必须等待')
        release.set()
        for t in threads:
            t.join(5)
        self.assertEqual(peak[0], 2)

    def test_slot_released_after_error_with_two_slots(self):
        for _ in range(3):
            with self.assertRaises(RuntimeError), T.request_slot(0, 2):
                raise RuntimeError('request failed')
        with T.request_slot(0, 2), T.request_slot(0, 2):
            pass       # 两个槽都已释放，可以同时再拿

    def test_downloader_uses_n_slots_and_counts_safely(self):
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
        jobs = [self.job(name=f'n{i}') for i in range(12)]
        result = self.dl(Client(), slots=2).run(jobs, workers=4)
        self.assertEqual(state['peak'], 2)
        self.assertEqual((result['ok'], result['requests']), (12, 12))
        self.assertTrue(all(j.done() for j in jobs))

    def test_oversubscribed_executors_never_exceed_slots(self):
        # 执行者 = 槽数 × 2：多出的执行者只在槽外做事（解码、写盘），在途请求仍不超过槽数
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
        jobs = [self.job(name=f'o{i}') for i in range(12)]
        with patch.object(T, 'OVERSUB', 2):
            result = self.dl(Client(), slots=2).run(jobs, workers=4)
        self.assertEqual(state['peak'], 2)
        self.assertEqual((result['ok'], result['requests']), (12, 12))

    def test_denied_stops_all_slots(self):
        fake = Fake()
        fake.option_history_eod = lambda **_: (_ for _ in ()).throw(RuntimeError('PERMISSION_DENIED'))
        jobs = [self.job(name=f'd{i}') for i in range(6)]
        result = self.dl(fake, slots=2).run(jobs)
        self.assertLessEqual(result['requests'], 2)
        self.assertEqual(result['stopped'] + len(result['fail']), 6)

    def test_tier_sets_first_day_slots_and_checks_account(self):
        jobs = T.plan_series('option-eod', ['QQQ'], date(2019, 1, 1), date(2020, 2, 29), 'month',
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

    def test_pacing_persists_between_callers(self):
        starts = []
        for _ in range(3):
            with T.request_slot(600):
                starts.append(time.time())
        self.assertTrue(all(b - a >= 0.095 for a, b in zip(starts, starts[1:])))

    def test_slot_is_released_on_error(self):
        with self.assertRaises(RuntimeError):
            with T.request_slot(0):
                raise RuntimeError('request failed')
        with T.request_slot(0):
            pass

    def test_partial_resume_and_month_completion(self):
        fake = Fake()
        dl = self.dl(fake)
        first = self.job(b=date(2024, 1, 5), partial=True)
        dl.run([first])
        self.assertTrue(first.done())
        self.assertEqual(dl.run([first])['requests'], 0)
        second = self.job(b=date(2024, 1, 8), partial=True)
        dl.run([second])
        self.assertEqual(fake.calls[-1][1:3], (date(2024, 1, 6), date(2024, 1, 8)))
        self.assertEqual(pl.read_parquet(second.out).height, 8)
        final = self.job(b=date(2024, 1, 31))
        dl.run([final])
        self.assertEqual(fake.calls[-1][1], date(2024, 1, 9))
        self.assertEqual(pl.read_parquet(final.out).height, 31)
        self.assertFalse(final.partial_path.exists())
        self.assertFalse(final.progress.exists())
        self.assertEqual(dl.run([final])['requests'], 0)

    def test_partial_nodata_has_explicit_coverage(self):
        fake = Fake(nodata={(2024, 1)})
        first = self.job(b=date(2024, 1, 5), partial=True)
        self.dl(fake).run([first])
        self.assertTrue(first.done())
        self.assertFalse(first.nodata.exists())
        second = self.job(b=date(2024, 1, 8), partial=True)
        self.dl(fake).run([second])
        self.assertEqual(fake.calls[-1][1], date(2024, 1, 6))
        self.assertTrue(second.done())

    def test_old_partial_without_watermark_is_refetched(self):
        job = self.job(partial=True)
        T._slim_option(_raw(job.a, job.a)).write_parquet(job.out)
        fake = Fake()
        self.dl(fake).run([job])
        self.assertEqual(fake.calls[0][1], job.a)
        self.assertEqual(pl.read_parquet(job.out).height, 8)

    def test_crash_between_parquet_and_watermark_does_not_duplicate(self):
        old = self.job(b=date(2024, 1, 3), partial=True)
        self.dl().run([old])
        current = self.job(partial=True)
        T._slim_option(_raw(current.a, current.b)).write_parquet(current.out)
        self.dl().run([current])
        self.assertEqual(pl.read_parquet(current.out).height, 8)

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
        job = self.job(partial=True)
        old = T._slim_option(_raw(job.a, job.a))
        old.write_parquet(job.out)
        with patch.object(pl.DataFrame, 'write_parquet', side_effect=OSError('disk full')):
            result = self.dl().run([job])
        self.assertEqual(len(result['fail']), 1)
        self.assertEqual(pl.read_parquet(job.out).height, 1)
        self.assertFalse(job.progress.exists())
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

    def test_invalid_parameters_fail_before_network(self):
        for rpm in (-1, float('nan'), float('inf')):
            with self.subTest(rpm=rpm), self.assertRaises(ValueError):
                T.Downloader(Fake(), rpm=rpm)
        with self.assertRaises(ValueError):
            self.dl().run([], workers=0)
        with self.assertRaises(ValueError):
            self.dl(retries=-1)

    def test_plan_rpm_zero_and_cached_run_do_not_authenticate(self):
        args = ['option-eod', 'QQQ', '--start', '2024-01-01', '--end', '2024-01-08', '--max-dte', '7',
                '--cache', str(self.root), '--rpm', '0']
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected authentication')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(T.main(args + ['--plan']), 0)
            jobs = T.plan_series('option-eod', ['QQQ'], date(2024, 1, 1), date(2024, 1, 8), 'month',
                                 {'max_dte': 7, 'strike_range': None, 'right': 'both'}, self.root)
            self.dl().run(jobs)
            self.assertEqual(T.main(args), 0)

    def test_cli_cache_does_not_change_session_lock(self):
        args = ['option-eod', 'QQQ', '--start', '2024-01-01', '--end', '2024-01-08', '--cache', str(self.root), '--rpm', '0']
        with patch.object(T, 'SingleSession') as session, patch.object(T, 'make_client', return_value=Fake()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(T.main(args), 0)
        session.assert_called_once_with()

    def test_default_chunk_is_year_for_stock_and_month_for_options(self):
        base = ['--start', '2024-01-01', '--end', '2025-12-31', '--cache', str(self.root), '--plan']
        with patch.object(T, 'plan_series', wraps=T.plan_series) as plan, contextlib.redirect_stdout(io.StringIO()):
            T.main(['stock-eod', 'QQQ'] + base)
            T.main(['option-eod', 'QQQ', '--max-dte', '7'] + base)
            T.main(['stock-eod', 'QQQ', '--chunk', 'month'] + base)
        self.assertEqual([c.args[4] for c in plan.call_args_list], ['year', 'month', 'month'])
        jobs = T.plan_series('stock-eod', ['QQQ'], date(2024, 1, 1), date(2025, 12, 31), 'year', {}, self.root)
        self.assertEqual([j.path.name for j in jobs],
                         ['QQQ_stock_eod_20240101_20241231.parquet', 'QQQ_stock_eod_20250101_20251231.parquet'])

    def test_load_range_reuses_aligned_chunks_and_watermark(self):
        rights = []
        class Client(Fake):
            def option_history_eod(inner, *args, **kwargs):
                rights.append(kwargs['right'])
                return super().option_history_eod(*args, **kwargs)
        fake = Client()
        load = lambda a, b: T.load_range('put-eod', 'QQQ', a, b, {'max_dte': 16}, cache=self.root)
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 10)), patch.object(T, 'make_client', return_value=fake):
            df = load(date(2023, 12, 15), date(2024, 1, 8))
        self.assertEqual(list(df.columns), list(T.SCHEMAS['put-eod']))
        self.assertEqual((df['date'].min(), df['date'].max(), df.height), (date(2023, 12, 15), date(2024, 1, 8), 25))
        self.assertEqual([c[1:3] for c in fake.calls], [(date(2023, 12, 1), date(2023, 12, 31)), (date(2024, 1, 1), date(2024, 1, 10))])
        self.assertEqual(set(rights), {'put'})
        self.assertTrue((self.root / 'QQQ' / 'QQQ_put_eod_dte16_202312.parquet').exists())
        self.assertTrue((self.root / 'QQQ' / 'QQQ_put_eod_dte16_202401_partial.parquet').exists())
        # 水位已覆盖：任意子区间都不联网
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 10)), \
                patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')):
            self.assertEqual(load(date(2023, 12, 20), date(2024, 1, 31))['date'].max(), date(2024, 1, 10))
        # 过了几天：只补水位之后的日期
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 15)), patch.object(T, 'make_client', return_value=fake):
            later = load(date(2024, 1, 1), date(2024, 1, 31))
        self.assertEqual(fake.calls[-1][1:3], (date(2024, 1, 11), date(2024, 1, 15)))
        self.assertEqual(later.height, 15)

    def test_load_range_rejects_legacy_put_files_offline(self):
        path = self.root / 'QQQ' / 'QQQ_put_eod_dte16_202312.parquet'
        path.parent.mkdir(parents=True)
        legacy = T._slim_option(_raw(date(2023, 12, 1), date(2023, 12, 31))).drop('right')
        legacy.select('expiration', 'date', pl.exclude('expiration', 'date')).write_parquet(path)   # 旧文件列序不同
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')), self.assertRaises(FileNotFoundError):
            T.load_range('put-eod', 'QQQ', date(2023, 12, 1), date(2023, 12, 31), {'max_dte': 16},
                         cache=self.root, download=False)

    def test_load_range_stock_uses_year_files_for_any_range(self):
        calls = []
        class Client:
            def stock_history_eod(inner, sym, a, b):
                calls.append((a, b))
                return _raw(a, b).with_columns(open=pl.lit(1.0), high=pl.lit(2.0), low=pl.lit(0.5))
        with patch.object(T, 'make_client', return_value=Client()):
            self.assertEqual(T.load_range('stock-eod', 'QQQ', date(2024, 3, 1), date(2024, 3, 31), cache=self.root).height, 31)
        self.assertEqual(calls, [(date(2024, 1, 1), date(2024, 12, 30)), (date(2024, 12, 31), date(2024, 12, 31))])  # 闰年 366 天
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')):
            self.assertEqual(T.load_range('stock-eod', 'QQQ', date(2024, 7, 1), date(2024, 7, 31), cache=self.root).height, 31)

    def test_load_range_empty_ranges_do_not_authenticate(self):
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')), \
                patch.object(T, 'FIRST', T.TIERS['free'][1]):
            before = T.load_range('stock-eod', 'QQQ', date(2020, 1, 1), date(2020, 12, 31), cache=self.root)
            future = T.load_range('put-eod', 'QQQ', T.last_complete_day() + timedelta(days=1), date(2100, 1, 1),
                                  {'max_dte': 7}, cache=self.root)
        self.assertEqual(dict(before.schema), T.SCHEMAS['stock-eod'])
        self.assertTrue(before.is_empty() and future.is_empty())

    def test_load_range_raises_instead_of_returning_partial_data(self):
        fake = Fake()
        fake.option_history_eod = lambda **_: (_ for _ in ()).throw(RuntimeError('PERMISSION_DENIED'))
        with patch.object(T, 'make_client', return_value=fake), self.assertRaises(RuntimeError):
            T.load_range('put-eod', 'QQQ', date(2024, 1, 1), date(2024, 1, 31), {'max_dte': 7}, cache=self.root)

    def test_put_eod_cli_names_match_sellput_cache(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            T.main(['put-eod', 'QQQ', '--max-dte', '45', '--start', '2024-01-01', '--end', '2024-02-29',
                    '--cache', str(self.root), '--plan'])
        self.assertIn('QQQ_put_eod_dte45_202401.parquet', out.getvalue())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            T.main(['put-eod', 'QQQ', '--cache', str(self.root), '--plan'])      # 缺 --max-dte

    def test_sdk_client_is_reused(self):
        factory = unittest.mock.Mock(return_value=object())
        with patch.object(T, '_CLIENT', None), patch.dict(sys.modules, {'thetadata': types.SimpleNamespace(ThetaClient=factory)}):
            self.assertIs(T.make_client(), T.make_client())
        self.assertEqual(factory.call_count, 1)

    def test_stock_request_limit_and_schema(self):
        calls = []
        class Client:
            def stock_history_eod(inner, sym, a, b):
                calls.append((a, b))
                frame = _raw(a, b)
                return frame.with_columns(pl.lit(1.0).alias('open'), pl.lit(2.0).alias('high'), pl.lit(0.5).alias('low'))
        job = T.Job('stock-eod', 'QQQ', date(2024, 1, 1), date(2024, 12, 31), self.root / 'stock.parquet')
        self.dl(Client()).run([job])
        self.assertEqual([1 + (b - a).days for a, b in calls], [365, 1])
        self.assertEqual(pl.read_parquet(job.out).height, 366)

    def test_pipeline_overlap_and_simulated_benchmark(self):
        timings = {}
        original_write = T._atomic_parquet
        writing = threading.Event()
        overlap = []
        class Client(Fake):
            def option_history_eod(inner, *args, **kwargs):
                if writing.is_set():
                    overlap.append(True)
                time.sleep(0.04)
                return super().option_history_eod(*args, **kwargs)
        def slow_write(df, path, *args):
            writing.set()
            try:
                time.sleep(0.04)
                original_write(df, path, *args)
            finally:
                writing.clear()
        for workers in (1, 2):
            jobs = [self.job(name=f'bench{workers}_{i}') for i in range(10)]
            with patch.object(T, '_atomic_parquet', side_effect=slow_write):
                timings[workers] = self.dl(Client()).run(jobs, workers=workers)['seconds']
            self.assertTrue(all(j.done() for j in jobs))
        self.assertTrue(overlap, '写盘与下一个请求应有重叠')
        print(f'\nSIMULATED benchmark: serial={timings[1]:.3f}s pipeline={timings[2]:.3f}s ratio={timings[1] / timings[2]:.2f}x')


if __name__ == '__main__':
    unittest.main(verbosity=2)
