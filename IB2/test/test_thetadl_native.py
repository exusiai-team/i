"""thetadl 两种原始格式（官方 SDK / thetadatadx 原生）的离线验收：同一份数据两种写法，研究视图逐值相同；
hive 分区里两种文件混放时 load_range 照常拼接；hive.compact 不把两种格式拼进一个区间文件。
python -B -m pytest IB2/test/test_thetadl_native.py"""
import math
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


class TestNewEndpoints(unittest.TestCase):
    """A2：option-trade-quote、option-greeks1 的命名、数据集与视图。"""

    def test_names_round_trip(self):
        tq = {'max_dte': 10, 'right': 'both', 'strike_range': None, 'start': '0930', 'end': '1615'}
        g1 = {**tq, 'interval': '1m', 'end': '1600'}
        for ep, p, ds in (('option-trade-quote', tq, 'option_trade_quote'), ('option-greeks1', g1, 'option_greeks1_1m')):
            name = T._name(ep, 'QQQ', p, date(2024, 6, 1), date(2024, 6, 30))
            endpoint, params, span = T._parse_name('QQQ', name[:-8])
            self.assertEqual(endpoint, ep)
            self.assertEqual(T._norm(params), T._norm(p))
            self.assertEqual(span, (date(2024, 6, 1), date(2024, 6, 30)))
            self.assertEqual(hive.dataset_of(ep, p), ds)
            self.assertEqual(hive.depth(ds), 'month')
        self.assertEqual(T._name('option-trade-quote', 'QQQ', tq, date(2024, 6, 1), date(2024, 6, 30)),
                         'QQQ_tq_0930-1615_dte10_202406.parquet')

    def test_trade_quote_view(self):
        df = pl.DataFrame([dict(symbol='QQQ', ms_of_day=34_201_241, sequence=1885845747, ext_condition1=255,
                                ext_condition2=255, ext_condition3=255, ext_condition4=255, condition=130, size=10,
                                exchange=6, price=0.3, quote_ms_of_day=34_201_120, bid_size=144, bid_exchange=47,
                                bid=0.28, bid_condition=50, ask_size=48, ask_exchange=47, ask=0.3, ask_condition=50,
                                date=20240611, expiration=20240614, strike=448.0, right='P')])
        v = T.research_view(df, 'option-trade-quote')
        r = v.row(0, named=True)
        self.assertEqual(str(r['time']), '09:30:01.241000')
        self.assertEqual(str(r['quote_time']), '09:30:01.120000')
        self.assertEqual((r['price'], r['bid'], r['right']), (30 * 0.01, 28 * 0.01, 'P'))
        self.assertEqual(dict(v.schema), T.SCHEMAS['option-trade-quote'])

    def test_greeks1_view(self):
        df = pl.DataFrame([dict(symbol='QQQ', ms_of_day=34_200_000, bid=0.0, ask=0.0, delta=0.99999, theta=0.0, vega=0.0,
                                rho=0.0, epsilon=0.0, **{'lambda': 0.0}, implied_volatility=0.0, iv_error=100.0,
                                underlying_ms_of_day=34_200_000, underlying_price=463.55, date=20240611,
                                underlying_date=20240611, expiration=20240614, strike=320.0, right='C')])
        r = T.research_view(df, 'option-greeks1').row(0, named=True)
        self.assertTrue(math.isnan(r['bid']) and math.isnan(r['ask']))
        self.assertEqual((r['delta'], r['underlying_price']), (0.99999, 46355 * 0.01))

    def test_band_name_and_contracts(self):
        p = {'max_dte': 10, 'right': 'both', 'strike_range': None, 'interval': '1s', 'start': '0930', 'end': '1615',
             'band': 3, 'nexp': 2}
        name = T._name('option-quote-band', 'QQQ', p, date(2024, 6, 1), date(2024, 6, 30))
        self.assertEqual(name, 'QQQ_quoteb_1s_0930-1615_b3_n2_dte10_202406.parquet')
        self.assertEqual(T._norm(T._parse_name('QQQ', name[:-8])[1]), T._norm(p))
        self.assertEqual(hive.dataset_of('option-quote-band', p), 'option_quoteb_1s')
        full = {k: v for k, v in p.items() if k not in ('band', 'nexp')}
        self.assertFalse(T._superset('option-quote-band', full, T.job_at('option-quote-band', 'QQQ', date(2024, 6, 1),
                                                                         date(2024, 6, 30), p)))

        class Fake:
            def option_history_eod(self, **kw):
                rows = []
                for e, base in ((20240611, 1.0), (20240612, 1.5), (20240614, 2.0)):
                    for k in range(440, 481, 5):
                        c, put = max(460 - k, 0) + base, max(k - 460, 0) + base      # 平价 ATM = 460
                        rows += [dict(expiration=e, strike=float(k), right='C', bid=c - 0.05, ask=c + 0.05),
                                 dict(expiration=e, strike=float(k), right='P', bid=put - 0.05, ask=put + 0.05)]
                return pl.DataFrame(rows).with_columns(date=pl.lit(20240611), ms_of_day=pl.lit(0))

        got = T._band_contracts(Fake(), 'QQQ', date(2024, 6, 11), p)
        self.assertEqual(sorted({e for e, _ in got}), [date(2024, 6, 11), date(2024, 6, 12)])     # nexp=2
        self.assertEqual(sorted({k for _, k in got}), [450.0, 455.0, 460.0, 465.0, 470.0])        # 460 ± 3%
        self.assertEqual(len(T._band_contracts(Fake(), 'QQQ', date(2024, 6, 11), full)), 3 * 9)  # 全链

    def test_new_endpoints_need_native(self):
        off = tdxclient.to_official(native_quote(), 'quote', 'QQQ')
        with self.assertRaises(ValueError):
            T.research_view(off, 'option-greeks1')


if __name__ == '__main__':
    unittest.main()
