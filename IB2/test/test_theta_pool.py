"""B11 名单（sellput/explore/theta_standard/pool.py）离线单测：抽样日、代码过滤、成交额、排名与并集，假客户端不联网。
uv run python -B -m pytest IB2/test/test_theta_pool.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_pool', HERE / 'pool.py')
pool = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = pool
_spec.loader.exec_module(pool)


def test_sample_day_is_second_wednesday_of_june_and_no_holiday():
    days = [pool.sample_day(y) for y in pool.YEARS]
    assert days[0] == date(2016, 6, 8) and days[-1] == date(2026, 6, 10) and date(2024, 6, 12) in days
    assert all(d.weekday() == 2 and d.month == 6 and 8 <= d.day <= 14 for d in days)     # 6-19 休市日不会抽到


def test_roots_keeps_plain_codes_only():
    assert pool.roots(['spy', 'SPY', 'BRK.B', 'XSP', '', '1ABC', 'AAPL7', 'ABCDEFGHIJK']) == ['AAPL7', 'SPY', 'XSP']


def eod(d, rows):
    return pl.DataFrame([dict(date=d, expiration=e, strike=1.0, right='C', close=c, volume=v) for e, c, v in rows])


def test_premium_only_counts_dte_within_limit():
    d = date(2024, 6, 12)
    df = eod(20240612, [(20240614, 1.5, 10), (20240726, 2.0, 5), (20240920, 3.0, 100), (20240612, 0.5, 2)])
    assert pool.premium(df, d) == (1.5 * 10 + 2.0 * 5 + 0.5 * 2) * 100      # 9-20 是 dte100，不算
    assert pool.premium(None, d) == 0.0 and pool.premium(pl.DataFrame(), d) == 0.0


def test_rank_day_with_fake_client():
    d = date(2024, 6, 12)

    class Fake:
        def __init__(self):
            self.calls = []

        def option_history_eod(self, symbol, expiration, start_date, end_date, max_dte):
            self.calls.append((symbol, expiration, start_date, end_date, max_dte))
            if symbol == 'DEAD':
                raise RuntimeError('NoDataFoundError No data found for request')
            if symbol == 'BAD':
                raise RuntimeError('boom')
            return eod(20240612, [(20240614, 1.0, {'AAA': 10, 'BBB': 3, 'ZERO': 0}[symbol])])

    pool.PAUSE = 0
    f = Fake()
    values, failed = pool.rank_day(f, d, ['AAA', 'BBB', 'ZERO', 'DEAD', 'BAD'], workers=2, log=lambda s: None)
    assert values == {'AAA': 1000.0, 'BBB': 300.0} and failed == ['BAD']
    assert ('AAA', '*', d, d, pool.MAX_DTE) in f.calls
    assert sum(1 for c in f.calls if c[0] == 'BAD') == pool.RETRIES + 1


def test_build_unions_yearly_top_and_drops_existing():
    days = {'2016-06-08': {'SPY': 9e9, 'OLD': 5e6, 'MID': 4e6, 'LOW': 1.0},
            '2026-06-10': {'SPY': 9e9, 'NEW': 8e6, 'MID': 7e6, 'LOW': 2.0}}
    out = pool.build(days, top=3, have={'SPY'})
    assert out['per_year']['2016-06-08'] == ['SPY', 'OLD', 'MID'] and out['per_year']['2026-06-10'] == ['SPY', 'NEW', 'MID']
    assert out['pool'] == ['NEW', 'OLD', 'MID'] and out['days'] == sorted(days)        # 最好名次：NEW、OLD 第 2，MID 第 3
    assert set(pool.build(days, top=10)['pool']).isdisjoint(pool.M.ALL79)


def test_v2_samples_june_and_december_up_to_last_complete_day():
    """2026-12-19 扩大名单（v2）：每年 6 月、12 月第二个周三，到最近完整交易日为止；默认去掉 79 只和 B16 的两只新股。"""
    days = pool.sample_days(date(2026, 12, 18))
    assert len(days) == 22 and days[-2:] == [date(2026, 6, 10), date(2026, 12, 9)]
    assert all(d.weekday() == 2 and d.month in (6, 12) and 8 <= d.day <= 14 for d in days)
    assert date(2026, 12, 9) not in pool.sample_days(date(2026, 12, 8))
    assert pool.TOP == 1000 and pool.VERSION == 2
    out = pool.build({'2026-12-09': {'SPCX': 9e9, 'ANT': 8e9, 'CRCL': 1e6}}, top=10)
    assert out['pool'] == ['CRCL'] and out['version'] == 2
