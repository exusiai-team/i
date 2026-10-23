"""yfdata：只读 hive yf_daily 的真实成交价视图（拆股还原），下载接口只剩 yf_daily。"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import hive as H
import yfdata as Y


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        df = pl.DataFrame({'date': [date(2021, 7, 19), date(2021, 7, 20), date(2024, 6, 7), date(2024, 6, 10)],
                           'open': [1.0, 2.0, 3.0, 4.0], 'high': [1.5, 2.5, 3.5, 4.5], 'low': [0.5, 1.5, 2.5, 3.5],
                           'close': [1.0, 2.0, 3.0, 4.0], 'adj': [0.9, 1.9, 2.9, 3.9], 'volume': [400.0, 40.0, 40.0, 4.0]})
        H.write(df, 'yf_daily', 'NVDA', 'NVDA.parquet', root=self.root)
        H.write(df, 'yf_daily', '_VIX', '_VIX.parquet', root=self.root)

    def test_daily_undoes_every_split_before_its_date(self):
        d = Y.daily('NVDA', root=self.root, splits={'NVDA': ((date(2021, 7, 20), 4), (date(2024, 6, 10), 10))})
        self.assertEqual(d.columns, ['date', 'open', 'high', 'low', 'close', 'adj', 'volume'])
        self.assertEqual(d['close'].to_list(), [40.0, 20.0, 30.0, 4.0])
        self.assertEqual(d['high'].to_list(), [60.0, 25.0, 35.0, 4.5])
        self.assertEqual(d['volume'].to_list(), [10.0, 4.0, 4.0, 4.0])
        self.assertEqual(d['adj'].to_list(), [0.9, 1.9, 2.9, 3.9])        # adj 是 yfinance 的复权收盘，不还原

    def test_index_key_and_missing(self):
        self.assertEqual(Y.daily('^VIX', root=self.root)['close'].to_list(), [1.0, 2.0, 3.0, 4.0])
        with self.assertRaises(FileNotFoundError):
            Y.daily('XYZ', root=self.root)

    def test_only_daily_download_left(self):
        for gone in ('yf_close', 'yfraw', 'yf_intraday', 'earnings'):
            self.assertFalse(hasattr(Y, gone), gone)


if __name__ == '__main__':
    unittest.main()
