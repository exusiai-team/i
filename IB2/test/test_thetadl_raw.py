"""SDK 响应原样落盘：列/类型/时区/值/空值/重复/行序与续传验收。"""
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import thetadl as T
from test_thetadl import _raw


def full(a, b):
    df = _raw(a, b).with_columns(
        pl.col('created').dt.replace_time_zone('America/New_York').dt.cast_time_unit('ms'),
        pl.lit(None, dtype=pl.String).alias('vendor_extra'),
        pl.lit(7, dtype=pl.UInt32).alias('count'),
        pl.lit(0.0).alias('open'), pl.lit(2.0).alias('high'), pl.lit(0.5).alias('low'))
    df = df.with_columns(pl.col('created').alias('last_trade'))
    return pl.concat([df.reverse(), df.head(1)])


class Client:
    def __init__(self):
        self.responses = []

    def option_history_eod(self, start_date, end_date, **kwargs):
        df = full(start_date, end_date)
        self.responses.append(df)
        return df

    def stock_history_eod(self, sym, a, b):
        return self.option_history_eod(a, b)

    def index_history_eod(self, sym, a, b):
        return self.option_history_eod(a, b)


class RawTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        lock = patch.object(T, 'REQUEST_LOCK', self.root / 'request.lock')
        lock.start()
        self.addCleanup(lock.stop)

    def test_all_endpoints_preserve_entire_response_exactly(self):
        for ep in set(T.ENDPOINTS) - T.INTRADAY:      # 盘中端点见 test_thetadl_intraday.py
            with self.subTest(endpoint=ep):
                client = Client()
                job = T.Job(ep, 'QQQ', date(2024, 1, 1), date(2024, 1, 5), self.root / f'{ep}.parquet')
                stats = T.Downloader(client, log=lambda _: None).run([job])
                self.assertEqual(stats['fail'], [])
                assert_frame_equal(pl.read_parquet(job.out), client.responses[0], check_exact=True)
                self.assertEqual(pl.read_parquet(job.out)['right'].unique().to_list(), ['PUT'])

    def test_partial_resume_preserves_response_order_and_duplicates(self):
        client = Client()
        dl = T.Downloader(client, log=lambda _: None)
        path = self.root / 'partial.parquet'
        first = T.Job('option-eod', 'QQQ', date(2024, 1, 1), date(2024, 1, 3), path, {}, True)
        final = T.Job('option-eod', 'QQQ', first.a, date(2024, 1, 5), path)
        self.assertEqual(dl.run([first])['fail'], [])
        self.assertEqual(dl.run([final])['fail'], [])
        assert_frame_equal(pl.read_parquet(final.out), pl.concat(client.responses), check_exact=True)

    def test_split_stock_preserves_sdk_order_and_types(self):
        client = Client()
        job = T.Job('stock-eod', 'QQQ', date(2024, 1, 1), date(2024, 12, 31), self.root / 'year.parquet')
        self.assertEqual(T.Downloader(client, log=lambda _: None).run([job])['fail'], [])
        self.assertEqual(len(client.responses), 2)
        assert_frame_equal(pl.read_parquet(job.out), pl.concat(client.responses), check_exact=True)

    def test_views_and_lazy_scans_never_change_raw_files(self):
        path = self.root / 'raw.parquet'
        raw = full(date(2024, 1, 1), date(2024, 1, 5))
        raw.write_parquet(path)
        before = path.read_bytes()
        for ep in set(T.ENDPOINTS) - T.INTRADAY:
            eager = T.read_eod(path, ep)
            assert_frame_equal(eager, T.scan_eod(path, ep).collect(), check_exact=True)
            self.assertIn('date', eager.columns)
        self.assertEqual(path.read_bytes(), before)

    def test_old_slim_file_is_not_a_completed_raw_job(self):
        path = self.root / 'slim.parquet'
        raw = full(date(2024, 1, 1), date(2024, 1, 5))
        T.research_view(raw).write_parquet(path)
        job = T.Job('option-eod', 'QQQ', date(2024, 1, 1), date(2024, 1, 5), path)
        self.assertFalse(job.done())

    def test_stock_partial_path_is_stable_and_appends_only_new_response(self):
        client = Client()
        dl = T.Downloader(client, log=lambda _: None)
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 3)):
            first = T.plan_series('stock-eod', ['QQQ'], date(2024, 1, 1), date(2024, 12, 31),
                                  'year', {}, self.root)[0]
            self.assertEqual(dl.run([first])['fail'], [])
        with patch.object(T, 'last_complete_day', return_value=date(2024, 1, 5)):
            later = T.plan_series('stock-eod', ['QQQ'], date(2024, 1, 1), date(2024, 12, 31),
                                  'year', {}, self.root)[0]
            self.assertEqual(later.path, first.path)
            self.assertEqual(dl.run([later])['fail'], [])
        self.assertEqual(client.responses[-1]['created'].dt.date().min(), date(2024, 1, 4))
        assert_frame_equal(pl.read_parquet(later.out), pl.concat(client.responses), check_exact=True)


if __name__ == '__main__':
    unittest.main()
