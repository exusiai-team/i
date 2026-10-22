"""原始缓存读取复用的离线验收：内存视图与直接下载相同，不把子集落盘；周末段不请求。
python -B -m unittest discover -s IB2/test -p 'test_thetadl*.py' -v
假服务端按 max_dte（含等号）与 right 过滤，与真实服务端的过滤语义一致（2026-09-30 用 138 个月真实下载核对过）。
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T  # noqa: E402


def chain(a: date, b: date) -> pl.DataFrame:
    rows, d = [], a
    while d <= b:
        if d.weekday() < 5:
            for dte in (3, 10, 40):
                for right in ('CALL', 'PUT'):
                    rows.append(dict(created=datetime(d.year, d.month, d.day, 17, 15), expiration=str(d + timedelta(days=dte)),
                                     strike=100.0 + dte, right=right, bid=1.0, ask=1.1, close=1.05, volume=dte, bid_size=1, ask_size=1))
        d += timedelta(days=1)
    return pl.DataFrame(rows, schema_overrides={'volume': pl.Int64, 'bid_size': pl.Int64, 'ask_size': pl.Int64})


class Server:
    """假服务端：期权按 max_dte / right 过滤；股票每个自然日一行。记录每次请求。"""
    def __init__(self):
        self.calls = []

    def option_history_eod(self, start_date, end_date, symbol, expiration, right, max_dte, strike_range):
        self.calls.append((start_date, end_date, right, max_dte, strike_range))
        df = chain(start_date, end_date)
        if max_dte:
            df = df.filter((pl.col('expiration').str.to_date() - pl.col('created').dt.date()).dt.total_days() <= max_dte)
        if right != 'both':
            df = df.filter(pl.col('right') == right.upper())
        if df.is_empty():
            raise RuntimeError('NoDataFoundError No data found')
        return df

    def stock_history_eod(self, symbol, start_date, end_date):
        self.calls.append((start_date, end_date))
        ds = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
        return pl.DataFrame({'created': [datetime(d.year, d.month, d.day, 17, 15) for d in ds], 'open': 1.0, 'high': 2.0,
                             'low': 0.5, 'close': 1.5, 'volume': pl.Series([1] * len(ds), dtype=pl.Int64)})


class DeriveTests(unittest.TestCase):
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

    def jobs(self, endpoint, params, a=date(2024, 1, 1), b=date(2024, 2, 29), cache=None, chunk='month'):
        return T.plan_series(endpoint, ['QQQ'], a, b, chunk, params, cache or self.root)

    def download(self, jobs, server=None, **kwargs):
        server = server or Server()
        stats = T.Downloader(server, rpm=0, log=lambda _: None, **kwargs).run(jobs)
        self.assertEqual(stats['fail'], [])
        return server, stats

    def read(self, jobs):
        return pl.concat([pl.read_parquet(j.out) for j in jobs if j.out.exists()])

    def direct(self, endpoint, params, **kwargs):
        """同一任务在空目录里直接下载的结果，作为推导的对照。"""
        other = self.root / 'direct'
        jobs = self.jobs(endpoint, params, cache=other, **kwargs)
        self.download(jobs, derive=False)
        return T.research_view(self.read(jobs), endpoint)

    def view(self, endpoint, params, a=date(2024, 1, 1), b=date(2024, 2, 29)):
        return T.load_range(endpoint, 'QQQ', a, b, params, cache=self.root, download=False)

    def hashes(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob('*.parquet')}

    def test_put_view_from_raw_superset_equals_download_without_writes(self):
        self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}))
        before = self.hashes()
        view = self.view('put-eod', {'max_dte': 10})
        self.assertEqual(before, self.hashes())
        self.assertFalse(any(j.out.exists() for j in self.jobs('put-eod', {'max_dte': 10})))
        assert_frame_equal(view, self.direct('put-eod', {'max_dte': 10}), check_exact=True)

    def test_smaller_dte_and_single_right_derived(self):
        self.download(self.jobs('option-eod', {'max_dte': 40, 'right': 'both'}))
        for params in ({'max_dte': 10, 'right': 'both'}, {'max_dte': 40, 'right': 'call'}, {'max_dte': 3, 'right': 'put'}):
            with self.subTest(params=params):
                before = self.hashes()
                view = self.view('option-eod', params)
                self.assertEqual(before, self.hashes())
                assert_frame_equal(view, self.direct('option-eod', params), check_exact=True)

    def test_non_supersets_still_download(self):
        self.download(self.jobs('put-eod', {'max_dte': 10}))
        cases = [('put-eod', {'max_dte': 40}),                                    # 更大的 max_dte
                 ('option-eod', {'max_dte': 10, 'right': 'both'}),                # 缺 call
                 ('option-eod', {'max_dte': 3, 'right': 'put', 'strike_range': 5})]  # strike_range 依赖 ATM
        for endpoint, params in cases:
            with self.subTest(endpoint=endpoint, params=params):
                server, stats = self.download(self.jobs(endpoint, params))
                self.assertEqual((len(server.calls), stats['derived']), (2, 0))

    def test_no_derive_flag_forces_network(self):
        self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}))
        server, stats = self.download(self.jobs('put-eod', {'max_dte': 10}), derive=False)
        self.assertEqual((len(server.calls), stats['derived']), (2, 0))

    def test_overlapping_stock_files_do_not_duplicate_rows(self):
        folder = self.root / 'QQQ'
        folder.mkdir()
        for a, b in ((date(2024, 1, 1), date(2024, 6, 30)), (date(2024, 4, 1), date(2024, 12, 31))):
            Server().stock_history_eod('QQQ', a, b).write_parquet(folder / f'QQQ_stock_eod_{a:%Y%m%d}_{b:%Y%m%d}.parquet')
        before = self.hashes()
        df = self.view('stock-eod', {}, b=date(2024, 12, 31))
        self.assertEqual((df.height, df['date'].n_unique()), (366, 366))
        self.assertEqual(before, self.hashes())
        self.assertEqual(dict(df.schema), T.SCHEMAS['stock-eod'])

    def test_downloader_does_not_persist_subset_of_partial_source(self):
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 12)):       # 周五
            self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}, b=date(2024, 1, 31)))
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 17)):
            put = self.jobs('put-eod', {'max_dte': 10}, b=date(2024, 1, 31))
            server, stats = self.download(put)
            self.assertTrue(put[0].done())
        self.assertEqual(server.calls, [(date(2024, 1, 1), date(2024, 1, 17), 'put', 10, None)])
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 17)):
            expected = self.direct('put-eod', {'max_dte': 10}, b=date(2024, 1, 31))
        assert_frame_equal(T.research_view(self.read(put), 'put-eod'), expected, check_exact=True)

    def test_legacy_slim_prefix_is_not_used_as_raw(self):
        folder = self.root / 'QQQ'
        folder.mkdir()
        ds = [date(2024, 1, 1) + timedelta(days=i) for i in range(151)]                 # 2024-01-01 .. 05-30
        pl.DataFrame({'date': ds, 'open': 1.0, 'high': 2.0, 'low': 0.5, 'close': 1.5, 'volume': 1}) \
            .write_parquet(folder / 'QQQ_stock_eod_20240101_20240530.parquet')
        jobs = self.jobs('stock-eod', {}, a=date(2024, 1, 1), b=date(2024, 12, 31), chunk='year')
        server, _ = self.download(jobs)
        self.assertEqual(server.calls, [(date(2024, 1, 1), date(2024, 12, 30)), (date(2024, 12, 31), date(2024, 12, 31))])
        self.assertEqual(self.read(jobs).height, 366)
        self.assertFalse(jobs[0].partial_path.exists() or jobs[0].progress.exists())

    def test_weekend_only_topup_makes_no_request(self):
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 12)):
            self.download(self.jobs('put-eod', {'max_dte': 10}, b=date(2024, 1, 31)))
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 14)):      # 周日
            jobs = self.jobs('put-eod', {'max_dte': 10}, b=date(2024, 1, 31))
            server, stats = self.download(jobs, derive=False)
            self.assertTrue(jobs[0].done())
        self.assertEqual((server.calls, stats['skipped']), ([], 1))

    def test_watermark_identity_ignores_default_params(self):
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 12)):
            verbose = self.jobs('option-eod', {'max_dte': 7, 'right': 'both', 'strike_range': None}, b=date(2024, 1, 31))
            self.download(verbose)
            terse = self.jobs('option-eod', {'max_dte': 7}, b=date(2024, 1, 31))
            self.assertIsNotNone(terse[0].coverage())
            self.assertTrue(terse[0].done())

    def test_corrupt_source_falls_back_to_network(self):
        self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}))
        (self.root / 'QQQ' / 'QQQ_eod_dte50_202401.parquet').write_bytes(b'broken' * 20)
        server, _ = self.download(self.jobs('put-eod', {'max_dte': 10}, b=date(2024, 1, 31)))
        self.assertEqual(len(server.calls), 1)

    def test_load_range_derives_without_authenticating(self):
        self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}))
        with patch.object(T, 'make_client', side_effect=AssertionError('unexpected network')):
            df = T.load_range('put-eod', 'QQQ', date(2024, 1, 10), date(2024, 2, 20), {'max_dte': 10}, cache=self.root)
        self.assertEqual((df['date'].min(), df['date'].max()), (date(2024, 1, 10), date(2024, 2, 20)))

    def test_cli_sym_dte_targets(self):
        args = ['--start', '2024-01-01', '--end', '2024-01-31', '--cache', str(self.root), '--plan']
        with contextlib.redirect_stdout(io.StringIO()) as out:
            T.main(['option-eod', 'QQQ:50', 'SPY:7'] + args)
        self.assertIn('QQQ_eod_dte50_202401.parquet', out.getvalue())
        self.assertIn('SPY_eod_dte7_202401.parquet', out.getvalue())
        for bad in (['option-eod', 'QQQ:x'], ['stock-eod', 'QQQ:5'], ['put-eod', 'QQQ']):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                T.main(bad + args)

    def test_cli_downloads_original_response_even_if_superset_exists(self):
        self.download(self.jobs('option-eod', {'max_dte': 50, 'right': 'both'}, b=date(2024, 1, 31)))
        args = ['put-eod', 'QQQ:10', '--start', '2024-01-01', '--end', '2024-01-31', '--cache', str(self.root)]
        server = Server()
        with patch.object(T, 'make_client', return_value=server), \
                patch.object(T, 'SingleSession', return_value=contextlib.nullcontext()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(T.main(args), 0)
        self.assertEqual(len(server.calls), 1)
        raw = pl.read_parquet(self.jobs('put-eod', {'max_dte': 10})[0].path)
        self.assertIn('created', raw.columns)
        self.assertEqual(raw['right'].unique().to_list(), ['PUT'])

    def test_raw_range_retains_all_columns_and_no_write(self):
        self.download(self.jobs('option-eod', {'max_dte': 50}))
        before = self.hashes()
        got = T.load_range('put-eod', 'QQQ', date(2024, 1, 10), date(2024, 1, 12), {'max_dte': 10},
                           cache=self.root, download=False, raw=True)
        want = Server().option_history_eod(date(2024, 1, 10), date(2024, 1, 12), 'QQQ', '*', 'put', 10, None)
        assert_frame_equal(got, want, check_exact=True)
        self.assertEqual(before, self.hashes())

    def test_explicit_strike_range_reads_its_own_raw_cache(self):
        params = {'max_dte': 10, 'strike_range': 5, 'right': 'both'}
        self.download(self.jobs('option-eod', params))
        self.assertGreater(self.view('option-eod', params).height, 0)

    def test_read_cached_uses_supersets_without_duplicate_dates(self):
        self.download(self.jobs('option-eod', {'max_dte': 50}))
        self.download(self.jobs('put-eod', {'max_dte': 10}))
        before = self.hashes()
        got = T.load_cached('put-eod', 'QQQ', {'max_dte': 10}, cache=self.root)
        assert_frame_equal(got, self.view('put-eod', {'max_dte': 10}), check_exact=True)
        self.assertEqual(before, self.hashes())

    def test_fingerprint_follows_content_not_mtime(self):
        """派生缓存的失效看内容：只改修改时间（HF 下载、同步、touch）、换路径（硬链接、拷贝）指纹不变，改写内容就变。"""
        import os
        import shutil
        self.download(self.jobs('option-eod', {'max_dte': 50}))
        files = sorted(self.root.rglob('QQQ_eod_dte50_*.parquet'))
        first = [T.fingerprint(f) for f in files]
        self.assertEqual(len(set(first)), len(files))
        for f in files:
            t = f.stat().st_mtime + 100
            os.utime(f, (t, t))
        self.assertEqual([T.fingerprint(f) for f in files], first)
        copy = self.root / 'copy.parquet'
        shutil.copyfile(files[0], copy)
        self.assertEqual(T.fingerprint(copy), first[0])
        pl.read_parquet(files[0]).head(5).write_parquet(files[0], **T.PARQUET)
        self.assertNotEqual(T.fingerprint(files[0]), first[0])
        self.assertEqual(T.fingerprint(files[1]), first[1])
        other = self.root / 'x.json'
        other.write_text('{"a": 1}')
        h = T.fingerprint(other)
        other.write_text('{"a": 22}')
        self.assertNotEqual(T.fingerprint(other), h)


if __name__ == '__main__':
    unittest.main(verbosity=2)
