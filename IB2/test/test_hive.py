"""data/extra 原地加 hive 目录：每类只链超集、标记文件跟着走、当月与 _partial 不动、旧路径不删、内容不变。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import hive as H

THROUGH = (2026, 9)


def quote(n=2, sym='SPXW'):
    return pl.DataFrame({'symbol': [sym] * n, 'expiration': ['2024-04-05'] * n, 'strike': [5000.0 + i for i in range(n)]})


class HiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'extra'

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, df=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.suffix == '.parquet':
            (quote() if df is None else df).write_parquet(p)
        else:
            p.write_text(df or '', encoding='utf-8')
        return p

    def build(self):
        return H.build(self.root, THROUGH)

    def hive_files(self):
        return sorted(p.relative_to(self.root).as_posix() for ds in H.DATASETS for p in (self.root / ds).rglob('*') if p.is_file())

    def test_only_superset_spec_is_linked_and_old_paths_stay(self):
        best = self.put('SPXW/SPXW_quote_1m_0930-1615_dte45_202404.parquet', quote(3))
        sub = self.put('theta/raw/SPXW/SPXW_quote_1m_0930-1600_dte10_202404.parquet')
        self.put('theta/raw/SPXW/SPXW_quote_1m_1500-1600_dte10_202404.parquet')
        drop = self.build()
        self.assertEqual(self.hive_files(), ['option_quote_1m/underlying=SPXW/year=2024/month=04/SPXW_quote_1m_0930-1615_dte45_202404.parquet'])
        self.assertTrue(os.path.samefile(best, self.root / self.hive_files()[0]))
        self.assertTrue(sub.exists())
        self.assertEqual(sorted(drop['src']), ['theta/raw/SPXW/SPXW_quote_1m_0930-1600_dte10_202404.parquet',
                                               'theta/raw/SPXW/SPXW_quote_1m_1500-1600_dte10_202404.parquet'])
        self.assertEqual(set(drop['kind']), {'subset'})
        self.assertEqual(drop['superset'].to_list()[0], ['SPXW/SPXW_quote_1m_0930-1615_dte45_202404.parquet'])

    def test_month_with_only_subset_is_an_error(self):
        self.put('SPXW/SPXW_quote_1m_0930-1615_dte45_202404.parquet')
        self.put('theta/raw/SPXW/SPXW_quote_1m_0930-1600_dte10_202603.parquet')
        with self.assertRaises(ValueError):
            self.build()

    def test_scan_reads_hive_keys_and_original_values(self):
        a = quote(2, 'SPY')
        self.put('SPY/SPY_eod_dte120_202403.parquet', a)
        self.put('SPY/SPY_eod_dte120_202404.parquet', quote(3, 'SPY'))
        self.put('theta/raw/IWM/IWM_eod_dte120_202403.parquet', quote(1, 'IWM'))
        self.put('COIN/COIN_eod_dte120_202001.nodata')
        self.build()
        got = H.scan('option_eod', self.root).filter((pl.col('underlying') == 'SPY') & (pl.col('month') == 3)).collect()
        assert_frame_equal(got.drop('underlying', 'year', 'month'), a)
        self.assertEqual(got.schema['year'], pl.Int16)

    def test_nodata_and_gaps_follow_the_superset(self):
        self.put('COIN/COIN_eod_dte120_202001.nodata')
        self.put('theta/raw/COIN/COIN_eod_dte50_202001.nodata')
        self.put('RUTW/RUTW_quote_1m_0930-1615_dte45_202008.parquet')
        self.put('RUTW/RUTW_quote_1m_0930-1615_dte45_202008.gaps.json', '{"gaps": []}')
        drop = self.build()
        self.assertEqual(self.hive_files(), [
            'option_eod/underlying=COIN/year=2020/month=01/COIN_eod_dte120_202001.nodata',
            'option_quote_1m/underlying=RUTW/year=2020/month=08/RUTW_quote_1m_0930-1615_dte45_202008.gaps.json',
            'option_quote_1m/underlying=RUTW/year=2020/month=08/RUTW_quote_1m_0930-1615_dte45_202008.parquet'])
        self.assertEqual(drop.filter(pl.col('nodata'))['src'].to_list(), ['theta/raw/COIN/COIN_eod_dte50_202001.nodata'])

    def test_current_month_and_partials_are_left_alone(self):
        self.put('AAPL/AAPL_eod_dte120_202609.parquet')
        self.put('AAPL/AAPL_eod_dte120_20261001_20261015.parquet')
        self.put('theta/raw/AAPL/AAPL_eod_dte50_20261001_20261012.parquet')
        self.put('AAPL/AAPL_stock_eod_20250101_20251231.parquet')
        self.put('AAPL/AAPL_stock_eod_20260101_20261231_partial.parquet')
        self.put('AAPL/AAPL_stock_eod_20260101_20261231.progress.json', '{}')
        drop = self.build()
        self.assertEqual(self.hive_files(), ['option_eod/underlying=AAPL/year=2026/month=09/AAPL_eod_dte120_202609.parquet',
                                             'stock_eod/underlying=AAPL/year=2025/AAPL_stock_eod_20250101_20251231.parquet'])
        self.assertEqual(drop.height, 0)

    def test_same_name_in_both_old_trees_is_a_duplicate(self):
        self.put('VIX/VIX_eod_dte120_202001.parquet')
        self.put('theta/raw/VIX/VIX_eod_dte120_202001.parquet')
        drop = self.build()
        self.assertEqual(drop.select('src', 'kind').rows(), [('theta/raw/VIX/VIX_eod_dte120_202001.parquet', 'duplicate')])
        self.assertTrue(os.path.samefile(self.root / self.hive_files()[0], self.root / 'VIX/VIX_eod_dte120_202001.parquet'))

    def test_at_time_keeps_each_time_as_key(self):
        self.put('theta/raw/IWM/IWM_at1530_dte10_202101.parquet')
        self.put('theta/raw/IWM/IWM_at1600_dte10_202101.parquet')
        self.build()
        got = H.scan('option_at', self.root).select('at').unique().sort('at').collect()
        self.assertEqual(got['at'].to_list(), [1530, 1600])

    def test_ref_is_not_touched(self):
        self.put('ref/calendar/calendar_2024.parquet')
        self.build()
        self.assertEqual(self.hive_files(), [])
        self.assertTrue((self.root / 'ref/calendar/calendar_2024.parquet').exists())

    def test_rebuild_is_idempotent_and_drops_stale_links(self):
        self.put('AAPL/AAPL_eod_dte120_202608.parquet')
        self.build()
        first = self.hive_files()
        self.build()
        self.assertEqual(self.hive_files(), first)
        stale = self.root / 'option_eod/underlying=AAPL/year=2020/month=01/AAPL_eod_dte120_202001.parquet'
        stale.parent.mkdir(parents=True)
        quote().write_parquet(stale)
        self.build()
        self.assertEqual(self.hive_files(), first)

    def test_no_dominating_spec_is_an_error(self):
        self.put('X/X_quote_1m_0930-1600_dte1_202101.parquet')
        self.put('X/X_quote_1m_1500-1600_dte10_202101.parquet')
        with self.assertRaises(ValueError):
            self.build()

    def test_schema_mismatch_in_dataset_is_an_error(self):
        self.put('SPY/SPY_oi_dte120_202001.parquet', quote())
        self.put('SPY/SPY_oi_dte120_202002.parquet', quote().with_columns(pl.col('strike').cast(pl.Int64)))
        with self.assertRaises(ValueError):
            self.build()


if __name__ == '__main__':
    unittest.main()
