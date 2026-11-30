"""thetadl 两种原始格式（官方 SDK / thetadatadx 原生）的离线验收：同一份数据两种写法，研究视图逐值相同；
hive 分区里两种文件混放时 load_range 照常拼接；hive.compact 不把两种格式拼进一个区间文件。
python -B -m pytest IB2/test/test_thetadl_native.py"""
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import hive  # noqa: E402
import tdxclient  # noqa: E402
import thetadl as T  # noqa: E402

I32 = pl.Int32


def native_quote(day=20240611, n_min=3, strike=404.78):
    rows = []
    for i in range(n_min):
        for right in ('C', 'P'):
            first = i == 0 and right == 'P'                          # 首分钟 put 还没有报价（官方为 NaN）
            rows.append(dict(symbol='QQQ', ms_of_day=34_200_000 + 60_000 * i,
                             bid_size=0 if first else 18, bid_exchange=0 if first else 6, bid=0.0 if first else 58.91,
                             bid_condition=0 if first else 50, ask_size=0 if first else 15,
                             ask_exchange=0 if first else 6, ask=0.0 if first else 59.04,
                             ask_condition=0 if first else 50, date=day, expiration=20240614, strike=strike, right=right))
    ints = {c: I32 for c in ('ms_of_day', 'bid_size', 'bid_exchange', 'bid_condition', 'ask_size', 'ask_exchange',
                             'ask_condition', 'date', 'expiration')}
    return pl.DataFrame(rows, schema_overrides=ints)


def native_eod(day=20240611):
    return pl.DataFrame([dict(symbol='QQQ', created_ms_of_day=62_162_906, last_trade_ms_of_day=0, open=0.0, high=0.0,
                              low=0.0, close=1.23, volume=5, count=2, bid_size=0, bid_exchange=0, bid=0.0,
                              bid_condition=0, ask_size=13, ask_exchange=60, ask=244.11, ask_condition=50, date=day,
                              expiration=20240621, strike=224.78, right='P')],
                        schema_overrides={c: I32 for c in ('date', 'expiration', 'bid_size', 'ask_size')})


def native_oi(day=20240611):
    return pl.DataFrame([dict(symbol='QQQ', ms_of_day=23_401_005, open_interest=214, date=day, expiration=20240621,
                              strike=224.78, right='C')], schema_overrides={'date': I32, 'expiration': I32})


class TestViewsBothFormats(unittest.TestCase):
    def check(self, native, kind, endpoint):
        official = tdxclient.to_official(native, kind, 'QQQ')
        a = T.research_view(native, endpoint)
        b = T.research_view(official, endpoint)
        assert_frame_equal(a, b, check_exact=True)
        a = T.research_view(native.lazy(), endpoint).collect()
        assert_frame_equal(a, b, check_exact=True)
        return a

    def test_quote(self):
        v = self.check(native_quote(), 'quote', 'option-quote')
        first = v.filter((pl.col('right') == 'P') & (pl.col('minute') == pl.time(9, 30)))
        self.assertTrue(first['bid'].is_nan().all())                      # "没有价格"还原成 NaN
        self.assertEqual(v['strike'][0], 40478 * 0.01)                     # 尾差还原

    def test_eod_keeps_zero(self):
        v = self.check(native_eod(), 'eod', 'option-eod')
        self.assertEqual(v['bid'][0], 0.0)                                 # EOD 不还原 NaN

    def test_oi(self):
        self.check(native_oi(), 'oi', 'option-oi')

    def test_raw_markers(self):
        self.assertTrue(T._native(native_quote().schema))
        self.assertFalse(T._native(tdxclient.to_official(native_quote(), 'quote', 'QQQ').schema))


class TestMixedPartition(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _write(self, df, ym):
        y, m = ym
        p = {'interval': '1m', 'start': '0930', 'end': '1600', 'max_dte': 30, 'strike_range': None, 'right': 'both'}
        job = T.job_at('option-quote', 'QQQ', date(y, m, 1), T._month_end(date(y, m, 1)), p, self.root)
        job.out.parent.mkdir(parents=True, exist_ok=True)
        T._atomic_parquet(df, job.out)
        return p

    def test_load_range_mixes_formats(self):
        old = tdxclient.to_official(native_quote(20240531), 'quote', 'QQQ')        # 5 月：官方格式旧文件
        p = self._write(old, (2024, 5))
        self._write(native_quote(20240603), (2024, 6))                             # 6 月：原生格式新文件
        got = T.load_range('option-quote', 'QQQ', date(2024, 5, 31), date(2024, 6, 3), p, cache=self.root,
                           download=False)
        want = pl.concat([T.research_view(old, 'option-quote'),
                          T.research_view(tdxclient.to_official(native_quote(20240603), 'quote', 'QQQ'), 'option-quote')])
        assert_frame_equal(got, want.sort(T._SORT['option-quote']), check_exact=True)
        lazy = T.load_cached('option-quote', 'QQQ', p, date(2024, 5, 31), date(2024, 6, 3), cache=self.root, lazy=True)
        assert_frame_equal(lazy.collect().sort(T._SORT['option-quote']), got, check_exact=True)


class TestCompactSplitsFormats(unittest.TestCase):
    def test_official_and_native_months_stay_apart(self):
        root = Path(tempfile.mkdtemp())
        try:
            folder = root / 'x'
            folder.mkdir()
            off = tdxclient.to_official(native_eod(20260105), 'eod', 'QQQ')
            off.write_parquet(folder / 'QQQ_eod_dte120_202601.parquet')
            off.write_parquet(folder / 'QQQ_eod_dte120_202602.parquet')
            native_eod(20261102).write_parquet(folder / 'QQQ_eod_dte120_202603.parquet')
            native_eod(20261202).write_parquet(folder / 'QQQ_eod_dte120_202604.parquet')
            hive.compact(folder)
            names = sorted(p.name for p in folder.glob('*.parquet'))
            self.assertEqual(names, ['QQQ_eod_dte120_202601-202602.parquet', 'QQQ_eod_dte120_202603-202604.parquet'])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
