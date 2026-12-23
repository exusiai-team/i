"""B15 补 12 月（sellput/explore/theta_standard/dec.py）离线单测：假 thetadl.main、假 hf，不联网。
uv run python -B -m pytest IB2/test/test_theta_dec.py -q
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_dec', HERE / 'dec.py')
dec = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = dec
_spec.loader.exec_module(dec)

SPECS = [('eod', ['option-eod', 'QQQ:3650', '--tier', 'standard', '--start', '2026-12-01', '--end', '2026-12-31']),
         ('oi', ['option-oi', 'QQQ:3650', '--tier', 'standard', '--start', '2026-12-01', '--end', '2026-12-31'])]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(dec.M, 'DEC_FILE', tmp_path / 'dec.json')
    monkeypatch.setattr(dec, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(dec.M, 'dec_specs', lambda pool: SPECS)
    monkeypatch.setattr(dec.M, 'load_pool', lambda: None)
    monkeypatch.setattr(dec.T, 'last_complete_day', lambda: date(2026, 12, 16))
    monkeypatch.setattr(dec.T, 'ready_day', lambda: date(2026, 12, 16))
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {int(f'202612{d:02d}'): 5 for d in range(1, 32)})
    monkeypatch.setattr(dec, 'probe', lambda log: None)
    monkeypatch.setattr(dec.T, 'SingleSession', lambda *a: contextlib.nullcontext())
    hf, calls = [], []
    monkeypatch.setattr(dec.R, 'hf', lambda args: hf.append(args) or '')
    return tmp_path, hf, calls


def test_window_replaces_dates_and_adds_partial(tmp_path):
    a = dec.window(SPECS[0][1], date(2026, 12, 5), date(2026, 12, 16), tmp_path)
    assert a[a.index('--start') + 1] == '2026-12-05' and a[a.index('--end') + 1] == '2026-12-16'
    assert a[-5:] == ['--partial', '--cache', str(tmp_path), '--zstd-level', dec.ZSTD]
    assert SPECS[0][1][-1] == '2026-12-31'          # 原规格不改


def test_first_run_downloads_each_spec_and_records(env, monkeypatch):
    tmp, hf, calls = env
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    assert dec.main([]) == 0
    assert [c[0] for c in calls] == ['option-eod', 'option-oi'] and all(c[c.index('--start') + 1] == '2026-12-01' for c in calls)
    syncs = [h for h in hf if h[3] == 'sync']
    assert [h[-1] for h in syncs] == [f'hf://buckets/{dec.R.BUCKET}/partial/2026-12/{n}/1201-1216' for n in ('eod', 'oi')]
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['specs'] == {'eod': '2026-12-16', 'oi': '2026-12-16'} and st['through'] == '2026-12-16' and len(st['runs']) == 2
    assert hf[-1][-1].endswith('_meta/partial/dec.json')


def test_next_run_starts_after_through_and_skips_when_nothing_new(env, monkeypatch):
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-16', 'oi': '2026-12-12'}, 'through': '2026-12-12',
                                              'runs': []}), encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    assert dec.main([]) == 0
    assert len(calls) == 1 and calls[0][0] == 'option-oi' and calls[0][calls[0].index('--start') + 1] == '2026-12-13'
    assert json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))['through'] == '2026-12-16'
    calls.clear()
    assert dec.main([]) == 0 and calls == []          # 没有新走完的日子：什么都不下


def test_failed_spec_keeps_progress_and_returns_1(env, monkeypatch):
    tmp, hf, calls = env
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or (1 if argv[0] == 'option-eod' else 0))
    assert dec.main([]) == 1
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['specs'] == {'oi': '2026-12-16'} and st['through'] is None
    assert not any(h[3] == 'sync' and '/eod/' in h[-1] for h in hf)


def test_plan_is_offline(env, monkeypatch, capsys):
    monkeypatch.setattr(dec.T, 'main', lambda argv: pytest.fail('不该联网'))
    assert dec.main(['--plan']) == 0 and 'eod：2026-12-01 → 2026-12-16' in capsys.readouterr().out


class FakeClient:
    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0
        self._client = self

    def subscription_info(self):
        return [('options', 'STANDARD')]

    def option_history_eod(self, **kw):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def test_probe_needs_two_denials_to_call_it_ended(monkeypatch):
    c = FakeClient([RuntimeError('gRPC status PermissionDenied: no access'), RuntimeError('gRPC status PermissionDenied: no')])
    monkeypatch.setattr(dec.T, 'make_client', lambda tier: c)
    slept = []
    assert 'PermissionDenied' in dec.probe(lambda s: None, sleep=slept.append) and c.calls == 2 and slept == [dec.PROBE_PAUSE]
    c = FakeClient([RuntimeError('gRPC status PermissionDenied: x')])            # 第二次过了：订阅还在
    monkeypatch.setattr(dec.T, 'make_client', lambda tier: c)
    assert dec.probe(lambda s: None, sleep=lambda s: None) is None


def test_probe_tier_drop_is_ended_but_network_error_raises(monkeypatch):
    def low(tier):
        raise SystemExit('账户期权订阅为 free，低于声明的 standard')
    monkeypatch.setattr(dec.T, 'make_client', low)
    assert '低于' in dec.probe(lambda s: None, sleep=lambda s: None)
    monkeypatch.setattr(dec.T, 'make_client', lambda tier: FakeClient([RuntimeError('gRPC status Unavailable: timed out')]))
    with pytest.raises(RuntimeError):
        dec.probe(lambda s: None, sleep=lambda s: None)


def test_ended_is_recorded_and_b15_stops(env, monkeypatch):
    tmp, hf, calls = env
    monkeypatch.setattr(dec, 'probe', lambda log: 'PermissionDenied: subscription expired')
    monkeypatch.setattr(dec.T, 'main', lambda argv: pytest.fail('订阅停了不该再下'))
    assert dec.main([]) == 0
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['ended']['detail'].startswith('PermissionDenied') and hf[-1][-1].endswith('_meta/partial/dec.json')
    assert dec.M.b15(tmp / 'dec.json') == [] and '拒绝访问' in dec.summary_line(st)


def test_probe_error_means_try_later(env, monkeypatch):
    tmp, hf, calls = env
    def boom(log):
        raise RuntimeError('Unavailable')
    monkeypatch.setattr(dec, 'probe', boom)
    monkeypatch.setattr(dec.T, 'main', lambda argv: pytest.fail('探失败这次不下'))
    assert dec.main([]) == 1 and not (tmp / 'dec.json').exists()


def test_ready_day_waits_until_4am_et_and_skips_weekends():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo('America/New_York')
    T = dec.T
    assert T.ready_day(now=datetime(2026, 12, 22, 0, 1, tzinfo=ny)) == date(2026, 12, 18)    # 半夜刚过：12-21 还没出
    assert T.ready_day(now=datetime(2026, 12, 22, 4, 0, tzinfo=ny)) == date(2026, 12, 21)
    assert T.ready_day(now=datetime(2026, 12, 19, 0, 30, tzinfo=ny)) == date(2026, 12, 17)    # 周六半夜：周五还没出
    assert T.ready_day(now=datetime(2026, 12, 20, 12, 0, tzinfo=ny)) == date(2026, 12, 18)    # 周日：周五
    assert T.ready_day(now=datetime(2026, 12, 21, 3, 0, tzinfo=ny)) == date(2026, 12, 18)     # 周一凌晨 3 点：周五


def test_empty_trading_day_is_not_done_and_not_uploaded(env, monkeypatch):
    """2026-12-22 的事故：取到的交易日整项 0 行（还没出），以前照样记成已下完。现在不传、不记，返回 1 等下次。"""
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-15', 'oi': '2026-12-15'}, 'through': '2026-12-15',
                                              'runs': [], 'rewound': dec.REWIND_ID}), encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {})
    assert dec.main([]) == 1
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['specs'] == {'eod': '2026-12-15', 'oi': '2026-12-15'} and not any(h[3] == 'sync' and '/partial/' in h[-1] for h in hf)


def test_trailing_empty_day_uploads_up_to_the_day_before(env, monkeypatch):
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-13', 'oi': '2026-12-16'}, 'through': '2026-12-13',
                                              'runs': [], 'rewound': dec.REWIND_ID}), encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {20261214: 9, 20261215: 9})      # 12-16 还没出
    assert dec.main([]) == 1
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['specs']['eod'] == '2026-12-15'
    assert [h[-1] for h in hf if h[3] == 'sync' and '/partial/' in h[-1]] == \
        [f'hf://buckets/{dec.R.BUCKET}/partial/2026-12/eod/1214-1215']


def test_holiday_and_weekend_may_be_empty(env, monkeypatch):
    tmp, hf, calls = env
    monkeypatch.setattr(dec.T, 'ready_day', lambda: date(2026, 12, 28))
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-23', 'oi': '2026-12-28'}, 'through': '2026-12-23',
                                              'runs': [], 'rewound': dec.REWIND_ID}), encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {20261224: 3, 20261228: 3})      # 25 休市，26、27 周末
    assert dec.main([]) == 0
    assert json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))['specs']['eod'] == '2026-12-28'


def test_rewind_once_back_to_first_missing_day(env, monkeypatch):
    tmp, hf, calls = env
    st = {'specs': {'eod': '2026-12-22', 'ipo-eod': '2026-12-22', 'long13-oi': '2026-12-22', 'pool2-eod': '2026-12-19',
                    'oi': '2026-12-10'}, 'runs': []}
    assert dec.rewind(st, log=lambda s: None) is True
    assert st['specs'] == {'eod': '2026-12-17', 'ipo-eod': '2026-12-18', 'long13-oi': '2026-12-18',
                           'pool2-eod': '2026-12-19', 'oi': '2026-12-10'}
    st['specs']['eod'] = '2026-12-22'
    assert dec.rewind(st, log=lambda s: None) is False and st['specs']['eod'] == '2026-12-22'


def test_day_rows_counts_real_parquet(tmp_path):
    import polars as pl
    (tmp_path / 'a').mkdir()
    pl.DataFrame({'date': pl.Series([20261218, 20261218, 20261221], dtype=pl.Int32)}).write_parquet(tmp_path / 'a' / 'x.parquet')
    pl.DataFrame({'date': [date(2026, 12, 21)], 'v': [1]}).write_parquet(tmp_path / 'y.parquet')
    (tmp_path / 'z.nodata').write_text('')
    assert dec.day_rows(tmp_path) == {20261218: 2, 20261221: 2}
    assert dec.day_rows(tmp_path / 'a' / 'none') == {}


def test_hole_day_is_fetched_alone_and_progress_untouched(env, monkeypatch):
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-16', 'oi': '2026-12-16'}, 'through': '2026-12-16',
                                              'runs': [], 'rewound': dec.REWIND_ID, 'holes': {'eod': ['2026-12-10']}}),
                                  encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    assert dec.main([]) == 0
    assert len(calls) == 1 and calls[0][calls[0].index('--start') + 1] == calls[0][calls[0].index('--end') + 1] == '2026-12-10'
    assert [h[-1] for h in hf if h[3] == 'sync'] == [f'hf://buckets/{dec.R.BUCKET}/partial/2026-12/eod/1210-1210']
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert 'holes' not in st and st['specs'] == {'eod': '2026-12-16', 'oi': '2026-12-16'}


def test_hole_still_empty_twice_becomes_gap(env, monkeypatch):
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-16', 'oi': '2026-12-16'}, 'through': '2026-12-16',
                                              'runs': [], 'rewound': dec.REWIND_ID, 'holes': {'eod': ['2026-12-10']}}),
                                  encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {})
    assert dec.main([]) == 1
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['holes'] == {'eod': ['2026-12-10']} and st['empty_tries'] == {'eod': {'2026-12-10': 1}}
    assert dec.main([]) == 0
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert 'holes' not in st and st['gaps'] == {'eod': ['2026-12-10']}
    assert not any(h[3] == 'sync' and '/partial/' in h[-1] for h in hf)


def test_old_empty_day_inside_range_does_not_stall_forever(env, monkeypatch):
    tmp, hf, calls = env
    (tmp / 'dec.json').write_text(json.dumps({'specs': {'eod': '2026-12-09', 'oi': '2026-12-16'}, 'through': '2026-12-09',
                                              'runs': [], 'rewound': dec.REWIND_ID}), encoding='utf-8')
    monkeypatch.setattr(dec.T, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(dec, 'day_rows', lambda cache: {k: 1 for k in (20261211, 20261214, 20261215, 20261216)})
    assert dec.main([]) == 1                                         # 12-10 空：第一次挡住
    assert json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))['specs']['eod'] == '2026-12-09'
    assert dec.main([]) == 0                                         # 第二次还空：记 gaps，往后接着记
    st = json.loads((tmp / 'dec.json').read_text(encoding='utf-8'))
    assert st['specs']['eod'] == '2026-12-16' and st['gaps'] == {'eod': ['2026-12-10']}


def test_rewind_adds_holes_only_for_known_specs():
    st = {'specs': {'trade-quote': '2026-12-22', '1s-QQQ': '2026-12-22'}, 'runs': []}
    dec.rewind(st, log=lambda s: None)
    assert st['holes'] == {'trade-quote': ['2026-12-16'], '1s-QQQ': ['2026-12-16']}
    assert st['specs'] == {'trade-quote': '2026-12-17', '1s-QQQ': '2026-12-17'}
