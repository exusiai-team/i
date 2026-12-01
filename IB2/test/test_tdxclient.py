"""download/tdxclient.py 离线验收：thetadatadx 的列 → 官方 thetadata SDK 原始格式（列序、类型、值逐位）。
期望值按官方 SDK 的解码写法给出（价格 = 整数 × 0.01；price.type == 0 → NaN；时间 = 美东 Datetime(ms)）。
python -B -m pytest IB2/test/test_tdxclient.py"""
import math
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import tdxclient as X  # noqa: E402

NY = ZoneInfo('America/New_York')


def _quote(**over):
    row = dict(symbol='QQQ', ms_of_day=34_440_000, bid_size=18, bid_exchange=6, bid=58.91, bid_condition=50,
               ask_size=15, ask_exchange=6, ask=59.04, ask_condition=50, date=20240611, expiration=20240614,
               strike=404.78, right='C')
    row.update(over)
    i32 = {k: pl.Int32 for k in ('ms_of_day', 'bid_size', 'bid_exchange', 'bid_condition', 'ask_size', 'ask_exchange',
                                  'ask_condition', 'date', 'expiration')}
    return pl.DataFrame([row], schema_overrides=i32)


class TestToOfficial(unittest.TestCase):
    def test_quote_columns_types_and_order(self):
        out = X.to_official(_quote(), 'quote', 'QQQ')
        self.assertEqual(dict(out.schema), X.SCHEMAS['quote'])
        r = out.row(0, named=True)
        self.assertEqual(r['expiration'], '2024-06-14')
        self.assertEqual(r['right'], 'CALL')
        self.assertEqual(r['timestamp'], datetime(2024, 6, 11, 9, 34, tzinfo=NY))

    def test_price_tail_matches_official_decoding(self):
        r = X.to_official(_quote(), 'quote', 'QQQ').row(0, named=True)
        self.assertEqual(r['bid'], 5891 * 0.01)          # 58.910000000000004，与官方 SDK 逐位相同
        self.assertNotEqual(r['bid'], 58.91)
        self.assertEqual(r['strike'], 40478 * 0.01)      # 404.78000000000003
        self.assertEqual(r['ask'], 5904 * 0.01)

    def test_no_price_becomes_nan_but_real_zero_stays(self):
        none = X.to_official(_quote(bid=0.0, bid_size=0, bid_exchange=0, bid_condition=0,
                                    ask=0.0, ask_size=0, ask_exchange=0, ask_condition=0), 'quote', 'QQQ')
        self.assertTrue(math.isnan(none['bid'][0]) and math.isnan(none['ask'][0]))
        # 深虚值：bid 真的报 0（exchange / condition 有值），ask 0.01 —— 官方是 0.0，不是 NaN
        real = X.to_official(_quote(bid=0.0, bid_size=0, bid_exchange=6, bid_condition=50,
                                    ask=0.01, ask_size=638), 'quote', 'QQQ')
        self.assertEqual(real['bid'][0], 0.0)
        self.assertEqual(real['ask'][0], 1 * 0.01)

    def test_null_exchange_counts_as_zero_for_nan_rule(self):
        df = _quote(bid=0.0, bid_size=0, bid_condition=0).with_columns(pl.lit(None, pl.Int32).alias('bid_exchange'))
        self.assertTrue(math.isnan(X.to_official(df, 'quote', 'QQQ')['bid'][0]))

    def test_dst_fall_back_and_spring_forward(self):
        # 2024-11-03 美东 01:30 出现两次：取较早那次（EDT）；2024-03-10 02:30 不存在 → 空
        fall = X.to_official(_quote(date=20241103, ms_of_day=5_400_000), 'quote', 'QQQ')['timestamp'][0]
        self.assertEqual(fall.utcoffset().total_seconds(), -4 * 3600)
        spring = X.to_official(_quote(date=20240310, ms_of_day=9_000_000), 'quote', 'QQQ')['timestamp'][0]
        self.assertIsNone(spring)

    def test_eod_two_time_columns(self):
        df = pl.DataFrame([dict(symbol='QQQ', created_ms_of_day=62_162_906, last_trade_ms_of_day=0, open=0.0, high=0.0,
                                low=0.0, close=0.0, volume=0, count=0, bid_size=12, bid_exchange=7, bid=243.73,
                                bid_condition=50, ask_size=13, ask_exchange=60, ask=244.11, ask_condition=50,
                                date=20240611, expiration=20240621, strike=224.78, right='P')])
        r = X.to_official(df, 'eod', 'QQQ').row(0, named=True)
        self.assertEqual(r['created'], datetime(2024, 6, 11, 17, 16, 2, 906000, tzinfo=NY))
        self.assertEqual(r['last_trade'], datetime(2024, 6, 11, tzinfo=NY))
        self.assertEqual(r['bid'], 24373 * 0.01)
        self.assertEqual(r['right'], 'PUT')
        self.assertEqual(list(r), list(X.SCHEMAS['eod']))

    def test_eod_zero_stays_zero(self):
        # 官方 EOD 从不出现 NaN：价格 0 且元数据全 0 的是真 0（AAPL 2020-05-01 165P 等 16 行）
        df = pl.DataFrame([dict(symbol='AAPL', created_ms_of_day=64_866_725, last_trade_ms_of_day=47_855_089, open=0.01,
                                high=0.01, low=0.01, close=0.01, volume=1, count=1, bid_size=0, bid_exchange=0, bid=0.0,
                                bid_condition=0, ask_size=0, ask_exchange=0, ask=0.0, ask_condition=0, date=20200501,
                                expiration=20200501, strike=165.0, right='P')])
        r = X.to_official(df, 'eod', 'AAPL').row(0, named=True)
        self.assertEqual((r['bid'], r['ask']), (0.0, 0.0))

    def test_greeks_nan_rule_and_renamed_iv(self):
        df = pl.DataFrame([dict(symbol='QQQ', ms_of_day=34_200_000, bid=0.0, ask=0.0, delta=0.99999, theta=0.0, vega=0.0,
                                rho=0.0, epsilon=0.0, **{'lambda': 0.0}, implied_volatility=0.0, iv_error=100.0,
                                underlying_ms_of_day=34_200_000, underlying_price=463.55, date=20240611,
                                underlying_date=20240611, expiration=20240614, strike=320.0, right='C')])
        r = X.to_official(df, 'greeks1', 'QQQ').row(0, named=True)
        self.assertTrue(math.isnan(r['bid']) and math.isnan(r['ask']))
        self.assertEqual(r['implied_vol'], 0.0)
        self.assertEqual(r['delta'], 0.99999)                 # 非价格列原样
        self.assertEqual(r['underlying_price'], 46355 * 0.01)
        self.assertEqual(r['underlying_timestamp'], datetime(2024, 6, 11, 9, 30, tzinfo=NY))

    def test_missing_column_fails_loud(self):
        with self.assertRaises(KeyError):
            X.to_official(_quote().drop('ask_condition'), 'quote', 'QQQ')

    def test_empty_frame_keeps_schema(self):
        out = X.to_official(_quote().clear(), 'quote', 'QQQ')
        self.assertEqual(out.height, 0)
        self.assertEqual(dict(out.schema), X.SCHEMAS['quote'])


class TestMillsAndConvert(unittest.TestCase):
    def test_three_decimal_strike(self):
        # AAPL 拆股后的 100.625：只按"分"还原会变成 100.62
        r = X.to_official(_quote(strike=100.625, bid=0.345), 'quote', 'AAPL').row(0, named=True)
        self.assertEqual(r['strike'], 100625 * 0.001)
        self.assertEqual(r['bid'], 345 * 0.001)

    def test_convert_round_trip(self):
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
        import convert as C
        native = pl.concat([_quote(), _quote(strike=100.625, ms_of_day=34_500_000),
                            _quote(bid=0.0, bid_size=0, bid_exchange=0, bid_condition=0, ms_of_day=34_560_000)])
        official = X.to_official(native, 'quote', 'QQQ')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'f.parquet'
            official.write_parquet(p)
            self.assertEqual(C.convert_file(p, 'quote', 'QQQ')[0], 'converted')
            got = pl.read_parquet(p)
            self.assertEqual(got.columns, list(C.NATIVE['quote']))
            self.assertEqual(got['bid'].to_list(), [58.91, 58.91, 0.0])      # 去掉尾差、NaN → 0
            self.assertEqual(got['strike'].to_list(), [404.78, 100.625, 404.78])
            self.assertEqual(C.convert_file(p, 'quote', 'QQQ')[0], 'skipped')  # 已是原生格式


# ------------------------------------------------------------------ 断线换新客户端
class _FakeMD:
    def __init__(self, gen, fail):
        self.gen, self.fail = gen, fail

    def option_list_strikes(self, symbol, expiration):
        if self.fail:
            raise self.fail
        return pl.DataFrame({'strike': [100.0 + self.gen]})


class _FakeClient(X.Client):
    """不联网：_connect 交出 _FakeMD；first_fail 只让第 0 代客户端报这个错。"""

    def __init__(self, first_fail=None, connect_fail=False):
        self.first_fail, self.connect_fail, self.built = first_fail, connect_fail, 0
        self.official = False
        self._env, self._slots = None, None
        import threading
        self._lock = threading.Lock()
        self._gen = self.reconnects = 0
        self.meter = X.Meter(2)
        self._client, self._raw_md = self._connect()
        self._md = X._Guarded(self)

    def _connect(self):
        if self.built and self.connect_fail:
            raise RuntimeError('login failed')
        md = _FakeMD(self.built, self.first_fail if self.built == 0 else None)
        self.built += 1
        return object(), md


NET = RuntimeError('NetworkError: transport error (connection_closed): h2 connection closed: connection reset')


def test_broken_reconnects_and_reraises():
    c = _FakeClient(first_fail=NET)
    with pytest.raises(RuntimeError, match='transport error'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 1 and c.built == 2
    assert c.option_list_strikes('QQQ', '2024-06-21')['strike'].to_list() == [101.0]   # 新客户端


def test_concurrent_breaks_reconnect_once():
    c = _FakeClient(first_fail=NET)
    calls = [c._md.option_list_strikes for _ in range(4)]       # 4 个线程都在第 0 代上发出请求
    for fn in calls:
        with pytest.raises(RuntimeError):
            fn('QQQ', '2024-06-21')
    assert c.reconnects == 1 and c.built == 2


def test_other_errors_do_not_reconnect():
    c = _FakeClient(first_fail=RuntimeError('NoDataFoundError: No data found'))
    with pytest.raises(RuntimeError, match='No data'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 0 and c.built == 1


def test_reconnect_failure_keeps_old_and_reraises(capsys):
    c = _FakeClient(first_fail=NET, connect_fail=True)
    with pytest.raises(RuntimeError, match='transport error'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 0 and 'WARN tdxclient 换新客户端失败' in capsys.readouterr().out


def test_broken_patterns():
    assert X.broken(NET) and X.broken(RuntimeError('Stream removed'))
    assert not X.broken(RuntimeError('RESOURCE_EXHAUSTED: Too many concurrent requests'))


# ------------------------------------------------------------------ 计量（诊断行）
def test_guarded_counts_calls_and_fails():
    c = _FakeClient(first_fail=RuntimeError('NoDataFoundError: No data found'))
    with pytest.raises(RuntimeError):
        c.option_list_strikes('QQQ', '2024-06-21')
    s = c.meter.snapshot()
    assert (s['calls'], s['fails']) == (1, 1)
    assert c.meter._n == 0                           # 抛错也退出在途


def test_meter_busy_caps_at_slots(monkeypatch):
    """3 个调用同时在途、槽数 2：load 按 3 记，busy 按 2 记；槽占用 100%，每次服务耗时 = busy / 调用数。"""
    now = [0.0]
    monkeypatch.setattr(X.time, 'monotonic', lambda: now[0])
    m = X.Meter(2)
    a = m.snapshot()
    for _ in range(3):
        m.enter()
    now[0] = 10.0
    for _ in range(3):
        m.leave(True)
    m.add_rows(30_000)
    b = m.snapshot()
    assert (b['load'], b['busy'], b['calls'], b['rows']) == (30.0, 20.0, 3, 30_000)
    line = X.diagnose(a, b)
    assert line.startswith('诊断 0m：SDK 调用 3 次（失败 0）· 槽占用 100%')
    assert '每次 6.67s' in line and '每次 10.0千行' in line and '3 千行/s' in line and '在途均值 3.0' in line


def test_diagnose_without_calls_or_slots():
    a = {'t': 0.0, 'calls': 0, 'fails': 0, 'rows': 0, 'load': 0.0, 'busy': 0.0, 'slots': 0}
    b = {**a, 't': 300.0}
    assert X.diagnose(a, b) == '诊断 5m：SDK 调用 0 次（失败 0）· 槽占用 — · 每次 — · 每次 —行 · 0 千行/s · 在途均值 0.0'


if __name__ == '__main__':
    unittest.main()
