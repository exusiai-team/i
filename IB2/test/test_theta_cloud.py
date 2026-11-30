"""云端队列（sellput/explore/theta_standard/cloud.py）与 thetadl --skip-remote 离线单测：hf、gh、thetadl 子进程全换成假的。
uv run python -B -m pytest IB2/test/test_theta_cloud.py -q
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_cloud', HERE / 'cloud.py')
cloud = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cloud
_spec.loader.exec_module(cloud)
R, T = cloud.R, cloud.T

QUOTE = ['option-quote', 'QQQ:10', '--tier', 'standard', '--start', '2016-01-01', '--end', '2016-02-29']


def _no_net(*a, **k):
    raise AssertionError('单测里不许联网 / 调 hf / 调 gh')


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / 'extra'
    r.mkdir()
    monkeypatch.setattr(R, 'ROOT', r)
    monkeypatch.setattr(R, 'hf', _no_net)
    monkeypatch.setattr(cloud, 'gh', lambda *a, **k: '')
    return r


def _write(root: Path, rel: str, n: int) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'x' * n)
    return p


def test_skip_remote_drops_blocks_listed_remote(root, tmp_path):
    jobs, _, err = R.plan(QUOTE)
    assert err is None and len(jobs) == 2
    skip = tmp_path / 'skip.txt'
    skip.write_text(jobs[0].path.relative_to(root).as_posix() + '\n' + jobs[1].nodata.relative_to(root).as_posix(),
                    encoding='utf-8')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        T.main([*QUOTE, '--cache', str(root), '--plan', '--skip-remote', str(skip)])
    assert '2 块远端已有' in out.getvalue()
    assert '0 块，已缓存 0，待下载原始数据 0' in out.getvalue()


def test_upload_pass_frees_verified_intraday_only(root, monkeypatch):
    quote = 'option_quote_1m/underlying=QQQ/year=2016/month=1/QQQ_a.parquet'
    eod = 'option_eod/underlying=QQQ/year=2016/QQQ_eod.parquet'
    bad = 'option_quote_1m/underlying=QQQ/year=2016/month=2/QQQ_b.parquet'
    for rel, n in ((quote, 10), (eod, 20), (bad, 30)):
        _write(root, rel, n)
    _write(root, 'option_quote_1m/underlying=QQQ/year=2016/month=3/QQQ_c.parts/20160301.parquet', 5)
    _write(root, 'option_quote_1m/underlying=QQQ/year=2016/month=3/QQQ_c.tmp', 5)
    calls = []
    monkeypatch.setattr(R, 'sync', lambda: calls.append('sync'))
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {quote: 10, eod: 20, bad: 29})
    st = cloud.State(60)
    known = {}
    assert cloud.upload_pass(known, st) is True          # bad 大小不符，还没核对上
    assert calls == ['sync']
    assert not (root / quote).exists()                   # 核对一致的盘中 parquet 删掉
    assert (root / eod).exists() and (root / bad).exists()
    assert (st.up_files, st.freed, st.freed_bytes) == (2, 1, 10)
    assert set(known) == {quote, eod}


def test_hydrate_failure_skips_batch_without_download(root, monkeypatch):
    eod = ['option-eod', 'QQQ:120', '--tier', 'standard', '--start', '2016-01-01', '--end', '2016-02-29']
    rows = [('E-1', 'X', eod)]
    jobs, _, err = R.plan(eod)
    d = '/'.join(jobs[0].path.relative_to(root).as_posix().split('/')[:2])
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {f'{d}/year=2016/old.parquet': 1})

    def fail(args):
        raise RuntimeError('network down')
    monkeypatch.setattr(R, 'hf', fail)
    monkeypatch.setattr(cloud, 'run_thetadl', _no_net)
    st = cloud.State(60)
    st.batches['E-1'] = [0, len(jobs), '待下', 1.0]
    cloud.downloader(rows, {'E-1': (jobs, None)}, st, report=False)
    assert st.batches['E-1'][2].startswith('跳过') and st.complete is False and st.dl_done.is_set()


def test_render_progress_line(root):
    st = cloud.State(3600)
    st.batches = {'B1-1': [45, 189, '下载中', 1e8], 'B1-2': [0, 328, '待下', 1e8]}
    st.current, st.run_blocks, st.run_est, st.dl_seconds = 'B1-1', 45, 45e8, 900
    st.diag, st.recent = 'CPU 95% / 4 核 · 待压缩 3 块 1.2 GB', ['SPY 2026-10 32.9M行 120s']
    line, md = cloud.render(st, 8.1, 0.5, 80, 1.2)
    assert 'CPU 95%' in line and '待压缩 3 块' in md and '32.9M行' in md
    assert 'B1-1' in line and '45/189 块' in line and '█' in line and 'ETA' in line
    assert md.startswith(cloud.MARK) and '| B1-2 |' in md
