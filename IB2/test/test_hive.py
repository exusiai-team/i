"""data/extra 的 hive 布局：端点归哪个数据集、分区目录拼法、按窗口列分区、scan 读出分区键与原值、混入子集能查出来。"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import hive as H


def quote(n=2, sym='SPXW'):
    return pl.DataFrame({'symbol': [sym] * n, 'expiration': ['2024-04-05'] * n, 'strike': [5000.0 + i for i in range(n)]})


class HiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'extra'

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, ds, sym, ym, name, df=None):
        p = H.path(ds, sym, name, ym // 100, ym % 100, self.root)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.suffix == '.parquet':
            (quote() if df is None else df).write_parquet(p)
        else:
            p.write_text('', encoding='utf-8')
        return p

    def test_dataset_of_endpoints(self):
        cases = {('option-eod', None): 'option_eod', ('put-eod', None): 'option_eod', ('option-oi', None): 'option_oi',
                 ('option-quote', '1m'): 'option_quote_1m', ('option-quote', '5m'): 'option_quote_5m',
                 ('option-at-time', None): 'option_at', ('stock-eod', None): 'stock_eod', ('index-eod', None): 'index_eod',
                 ('events', None): 'option_events'}
        for (endpoint, iv), ds in cases.items():
            self.assertEqual(H.dataset_of(endpoint, {'interval': iv} if iv else {}), ds, endpoint)
            self.assertEqual(H.depth(ds), 'year' if ds == 'option_events' else 'month')

    def test_path_follows_layout_depth(self):
        r = Path('/r')
        self.assertEqual(H.path('option_eod', 'SPY', 'f.parquet', 2024, 4, r).as_posix(),
                         '/r/option_eod/underlying=SPY/year=2024/month=04/f.parquet')
        self.assertEqual(H.path('option_events', 'AAPL', 'AAPL_20240131.parquet', 2024, root=r).as_posix(),
                         '/r/option_events/underlying=AAPL/year=2024/AAPL_20240131.parquet')
        self.assertEqual(H.path('yf_daily', '_GSPC', '_GSPC.parquet', root=r).as_posix(),
                         '/r/yf_daily/underlying=_GSPC/_GSPC.parquet')
        self.assertEqual(H.path('ib_1d', 'SOXL', 'x.parquet', root=r).as_posix(), '/r/ib_1d/underlying=SOXL/x.parquet')
        with patch.dict(H.LAYOUT, {'x_flat': 'flat'}):
            self.assertEqual(H.path('x_flat', None, 'x.parquet', root=r).as_posix(), '/r/x_flat/x.parquet')
        for gone in ('yf_raw', 'yf_adj', 'yf_1h', 'yf_5m', 'yf_1m', 'yf_earnings'):     # 2026-10-23 删：yf 只留 yf_daily
            with self.assertRaises(KeyError):
                H.depth(gone)
        with self.assertRaises(KeyError):
            H.path('nope', 'X', 'x.parquet', root=r)

    def test_write_and_scan_every_depth(self):
        df = quote(2, 'SPY')
        H.write(df, 'yf_daily', 'SPY', 'SPY.parquet', root=self.root)
        H.write(df, 'option_events', 'SPY', 'SPY_20240131.parquet', 2024, root=self.root)
        with patch.dict(H.LAYOUT, {'x_flat': 'flat'}):
            H.write(df, 'x_flat', None, 'x.parquet', root=self.root)
            assert_frame_equal(H.scan('x_flat', root=self.root).collect(), df)
        self.assertEqual(H.scan('yf_daily', 'SPY', root=self.root).collect().columns, [*df.columns, 'underlying'])
        self.assertEqual(H.scan('option_events', 'SPY', root=self.root).collect()['year'].to_list(), [2024, 2024])
        self.assertEqual(list(self.root.rglob('*.tmp')), [])
        with self.assertRaises(FileNotFoundError):
            H.scan('yf_daily', 'QQQ', root=self.root)

    def test_scan_with_sym_reads_only_pruned_partitions(self):
        for ym, n in ((202403, 1), (202404, 2), (202405, 3)):
            self.put('option_eod', 'SPY', ym, f'SPY_eod_dte120_{ym}.parquet', quote(n, 'SPY'))
        self.put('option_eod', 'IWM', 202404, 'IWM_eod_dte120_202404.parquet', quote(5, 'IWM'))
        got = H.scan('option_eod', 'SPY', date(2024, 4, 10), date(2024, 5, 2), root=self.root).collect()
        self.assertEqual(sorted(set(zip(got['year'], got['month']))), [(2024, 4), (2024, 5)])
        self.assertEqual((got.height, set(got['underlying'])), (5, {'SPY'}))

    def test_scan_reads_hive_keys_and_original_values(self):
        a = quote(2, 'SPY')
        self.put('option_eod', 'SPY', 202403, 'SPY_eod_dte120_202403.parquet', a)
        self.put('option_eod', 'SPY', 202404, 'SPY_eod_dte120_202404.parquet', quote(3, 'SPY'))
        self.put('option_eod', 'IWM', 202403, 'IWM_eod_dte120_202403.parquet', quote(1, 'IWM'))
        self.put('option_eod', 'COIN', 202001, 'COIN_eod_dte120_202001.nodata')
        got = H.scan('option_eod', root=self.root).filter((pl.col('underlying') == 'SPY') & (pl.col('month') == 3)).collect()
        assert_frame_equal(got.drop('underlying', 'year', 'month'), a)
        self.assertEqual(got.schema['year'], pl.Int16)

    def test_ohlc_1m_scans(self):
        a = pl.DataFrame({'code': ['US.SPY'] * 2, 'time_key': ['2024-04-01 04:01:00', '2024-04-01 04:02:00'], 'close': [1.0, 2.0]})
        self.put('ohlc_1m', 'SPY', 202404, 'SPY_ohlc_1m_ext_202404.parquet', a)
        self.put('ohlc_1m', 'COIN', 202001, 'COIN_ohlc_1m_ext_202001.nodata')
        got = H.scan('ohlc_1m', root=self.root).collect()
        assert_frame_equal(got.drop('underlying', 'year', 'month'), a)
        self.assertEqual(got['underlying'].to_list(), ['SPY', 'SPY'])

    def test_dirs_prunes_to_the_requested_window(self):
        for ym in (202311, 202312, 202401, 202402, 202403):
            self.put('option_eod', 'IWM', ym, f'IWM_eod_dte120_{ym}.parquet')
        names = lambda *ab: [(p.parent.name, p.name) for p in H.dirs('option_eod', 'IWM', self.root, *ab)]
        self.assertEqual(len(names()), 5)
        self.assertEqual(names(date(2023, 12, 15), date(2024, 2, 1)),
                         [('year=2023', 'month=12'), ('year=2024', 'month=01'), ('year=2024', 'month=02')])
        self.assertEqual(names(date(2024, 2, 10), date(2024, 2, 10)), [('year=2024', 'month=02')])
        self.assertEqual(names(date(2025, 1, 1), date(2025, 12, 31)), [])
        self.assertEqual(H.dirs('option_eod', 'NONE', self.root), [])

    def test_audit_flags_partitions_with_two_specs(self):
        self.put('option_eod', 'SPY', 202403, 'SPY_eod_dte120_202403.parquet')
        self.put('option_eod', 'SPY', 202404, 'SPY_eod_dte120_202404.parquet')
        self.put('option_eod', 'SPY', 202404, 'SPY_eod_dte50_202404.parquet')
        self.put('option_quote_1m', 'RUTW', 202008, 'RUTW_quote_1m_0930-1615_dte45_202008.parquet')
        H.path('option_quote_1m', 'RUTW', 'RUTW_quote_1m_0930-1615_dte45_202008.gaps.json', 2020, 8, self.root).write_text('{}')
        self.put('option_oi', 'COIN', 202001, 'COIN_oi_dte120_202001.nodata')
        bad = H.audit(self.root)
        self.assertEqual([p for p, _ in bad], ['option_eod/underlying=SPY/year=2024/month=04'])
        self.assertEqual(H.main(['audit', '--root', str(self.root)]), 1)


if __name__ == '__main__':
    unittest.main()
