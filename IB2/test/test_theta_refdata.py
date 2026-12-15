"""B13 参考数据（sellput/explore/theta_standard/refdata.py）离线单测：假客户端不联网，覆盖无权限、无数据、补到三条路。
uv run python -B -m pytest IB2/test/test_theta_refdata.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import polars as pl
import pytest

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_refdata', HERE / 'refdata.py')
rd = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rd
_spec.loader.exec_module(rd)

END = date(2026, 12, 14)


class Err(Exception):
    pass


class Fake:
    def __init__(self, rate=None, div=None, split=None):
        self.rate, self.div, self.split, self.calls = rate, div, split, []

    def _go(self, f, *a):
        self.calls.append(a)
        r = f(*a)
        if isinstance(r, Exception):
            raise r
        return r

    def interest_rate_history_eod(self, s, a, b):
        return self._go(self.rate, s, a, b)

    def corporate_action_dividend(self, s, a, b):
        return self._go(self.div, s, a, b)

    def corporate_action_split(self, s, a, b):
        return self._go(self.split, s, a, b)


@pytest.fixture(autouse=True)
def kinds(monkeypatch):
    """按异常文字分类，省掉 SDK 的异常类型；退避不真睡。"""
    def kind(e):
        m = str(e)
        return 'denied' if 'PERMISSION' in m else 'nodata' if 'NO_DATA' in m else 'transient' if 'TIMEOUT' in m else 'fatal'
    monkeypatch.setattr(rd.T, '_kind', kind)
    monkeypatch.setattr(rd.T.time, 'sleep', lambda s: None)


def rate_df(first):
    return pl.DataFrame({'created': [first, '2026-12-14'], 'rate': [0.01, 0.04]})


def test_rates_denied_stops_after_probe(tmp_path):
    c = Fake(rate=lambda s, a, b: Err('PERMISSION_DENIED: subscription FREE'))
    r = rd.rates(c, END, tmp_path, print)
    assert r['status'] == 'denied' and len(c.calls) == 1 and not (tmp_path / 'rate').exists()
    assert '利率没有权限' in rd.summary_line({'rates': r, 'dividend': {'status': 'nodata'}, 'split': {'status': 'nodata'}})


def test_rates_writes_only_when_earlier_than_existing(tmp_path):
    c = Fake(rate=lambda s, a, b: rate_df('2016-01-04' if s != 'TREASURY_Y30' else '2024-01-02'))
    r = rd.rates(c, END, tmp_path, lambda s: None)
    assert r['status'] == 'ok' and r['symbols']['SOFR'] == {'status': 'ok', 'rows': 2, 'first': '2016-01-04'}
    assert r['symbols']['TREASURY_Y30']['status'] == 'nodata'           # 只拿到 2024 起：跟原文件一样，不覆盖
    assert (tmp_path / 'rate' / 'SOFR_rate_eod.parquet').exists() and not (tmp_path / 'rate' / 'TREASURY_Y30_rate_eod.parquet').exists()
    assert len(c.calls) == 1 + len(rd.thetaref.RATES)


def test_rates_transient_retries_then_succeeds(tmp_path):
    n = {'k': 0}
    def flaky(s, a, b):
        n['k'] += 1
        return Err('TIMEOUT') if n['k'] == 1 else rate_df('2016-01-04')
    r = rd.rates(Fake(rate=flaky), END, tmp_path, lambda s: None)
    assert r['status'] == 'ok'


def test_rates_transient_exhausted_raises(tmp_path):
    with pytest.raises(Err):
        rd.rates(Fake(rate=lambda s, a, b: Err('TIMEOUT')), END, tmp_path, lambda s: None)


def test_actions_writes_symbols_with_records(tmp_path):
    def div(s, a, b):
        if s == 'SPY':
            return Err('NO_DATA')
        if s == 'TSM':
            return Err('bad symbol')
        return pl.DataFrame({'ex_dividend_date': [20240510], 'amount': [0.25]})
    r = rd.actions(Fake(div=div), 'dividend', END, tmp_path, lambda s: None)
    n = len(rd.EQUITIES)
    assert r['status'] == 'ok' and r['symbols'] == n - 2 and r['rows'] == n - 2 and list(r['refused']) == ['TSM']
    assert r['columns'] == ['ex_dividend_date', 'amount']
    assert (tmp_path / 'dividend' / 'AAPL_dividend.parquet').exists() and not (tmp_path / 'dividend' / 'SPY_dividend.parquet').exists()


def test_actions_denied_on_probe(tmp_path):
    c = Fake(split=lambda s, a, b: Err('PERMISSION_DENIED'))
    r = rd.actions(c, 'split', END, tmp_path, lambda s: None)
    assert r['status'] == 'denied' and c.calls == [(rd.PROBE_EQ, rd.START, END)]


def test_summary_line_ok():
    res = {'rates': {'status': 'ok', 'symbols': {'SOFR': {'status': 'ok', 'first': '2018-04-02'}, 'X': {'status': 'nodata'}}},
           'dividend': {'status': 'ok', 'symbols': 60, 'rows': 1500}, 'split': {'status': 'nodata'}}
    assert rd.summary_line(res) == '利率 1/2 个代号补到 2018-04-02 起；分红 60 只有记录、1500 行；拆股服务端无数据'


def test_equities_exclude_indices():
    assert 'AAPL' in rd.EQUITIES and 'SPY' in rd.EQUITIES and 'SPX' not in rd.EQUITIES and 'NDX' not in rd.EQUITIES
    assert len(rd.EQUITIES) == len(set(rd.EQUITIES))
