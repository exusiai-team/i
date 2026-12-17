"""B15 补 12 月（sellput/explore/theta_standard/dec.py）离线单测：假 thetadl.main、假 hf，不联网。
uv run python -B -m pytest IB2/test/test_theta_dec.py -q
"""
from __future__ import annotations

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
