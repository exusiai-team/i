"""HF 限流（429）处理的离线单测：run.hf_retry、run.hf（uvx 命令）、run.RetryApi。不联网。
uv run python -B -m pytest IB2/test/test_theta_hf.py -q
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402

LIMITED = ('ConnectionError: Rate limited: Request error: HTTP status client error (429 Too Many Requests), '
           'domain: https://huggingface.co/api/buckets/x/y/xet-write-token')


def test_rate_limited_matches_the_xet_token_error_only():
    assert R.rate_limited(LIMITED) and R.rate_limited('429 Too Many Requests')
    assert not R.rate_limited('404 not found') and not R.rate_limited('Connection reset by peer')


def test_retry_waits_a_full_window_then_succeeds():
    slept, n = [], {'i': 0}

    def call():
        n['i'] += 1
        if n['i'] < 3:
            raise RuntimeError(LIMITED)
        return 'ok'
    assert R.hf_retry(call, sleep=slept.append, log=lambda m: None) == 'ok'
    assert len(slept) == 2 and all(R.RATE_WINDOW < s <= R.RATE_WINDOW + 60 for s in slept)   # 固定窗口：等满一个窗口


def test_retry_gives_up_after_tries_and_passes_other_errors_through():
    slept = []
    with pytest.raises(RuntimeError, match='429'):
        R.hf_retry(lambda: (_ for _ in ()).throw(RuntimeError(LIMITED)), tries=3, sleep=slept.append, log=lambda m: None)
    assert len(slept) == 2
    slept.clear()
    with pytest.raises(ValueError):
        R.hf_retry(lambda: (_ for _ in ()).throw(ValueError('bad')), sleep=slept.append, log=lambda m: None)
    assert slept == []


def test_hf_command_retries_on_429(monkeypatch):
    out = iter([subprocess.CompletedProcess([], 1, '', LIMITED), subprocess.CompletedProcess([], 0, 'done', '')])
    monkeypatch.setattr(R.subprocess, 'run', lambda *a, **k: next(out))
    monkeypatch.setattr(R.time, 'sleep', lambda s: None)
    assert R.hf(['uvx', 'hf', 'buckets', 'cp', 'a', 'b']) == 'done'


def test_hf_command_other_failure_is_immediate(monkeypatch):
    calls = []
    monkeypatch.setattr(R.subprocess, 'run', lambda *a, **k: calls.append(1) or subprocess.CompletedProcess([], 1, '', '404 nope'))
    with pytest.raises(RuntimeError, match='404'):
        R.hf(['uvx', 'hf', 'buckets', 'cp', 'a', 'b'])
    assert calls == [1]


def test_retry_api_wraps_methods_and_expands_generators(monkeypatch):
    monkeypatch.setattr(R.time, 'sleep', lambda s: None)

    class Inner:
        n = 0
        name = 'plain attr'

        def get_bucket_paths_info(self, bucket, paths):
            def gen():
                yield from paths[:1]
                Inner.n += 1
                if Inner.n == 1:                       # 翻页翻到一半撞上限流：整个重来，不漏后半
                    raise RuntimeError(LIMITED)
                yield from paths[1:]
            return gen()
    api = R.RetryApi(Inner())
    assert api.get_bucket_paths_info('b', ['p1', 'p2']) == ['p1', 'p2'] and Inner.n == 2
    assert api.name == 'plain attr'
