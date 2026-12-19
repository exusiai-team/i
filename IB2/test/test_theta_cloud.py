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
    monkeypatch.setattr(cloud, 'INTENTS', set())
    return r


def _write(root: Path, rel: str, n: int) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'x' * n)
    return p


def test_rewrite_streams_row_groups_exactly(tmp_path):
    """流式重写：行数、schema 不变，逐值相同（NaN、空值、带时区时间）；压缩成 zstd 19；读回有出入就报错。"""
    from datetime import datetime

    import polars as pl
    import pyarrow.parquet as pq
    n = 30_000
    df = pl.DataFrame({'a': range(n), 'b': [float('nan'), 1.5, None] * (n // 3), 'c': ['x', None, 'y'] * (n // 3),
                       't': pl.datetime_range(datetime(2026, 10, 1, 9, 30), datetime(2026, 10, 1, 9, 30, 0, n - 1),
                                              '1us', eager=True, time_zone='America/New_York')})
    src, dst = tmp_path / 's.parquet', tmp_path / 'd.parquet'
    df.lazy().sink_parquet(src, compression='zstd', compression_level=3, row_group_size=4_000)
    assert pq.ParquetFile(src).num_row_groups > 1
    assert rc.rewrite(src, dst) == n
    a, b = pq.ParquetFile(src), pq.ParquetFile(dst)
    assert b.metadata.num_rows == a.metadata.num_rows and pl.read_parquet_schema(dst) == pl.read_parquet_schema(src)
    assert b.metadata.row_group(0).column(0).compression == 'ZSTD'
    pl.testing.assert_frame_equal(pl.read_parquet(dst), df, check_exact=True)

    # 读回时数据有出入（行序被倒过来）：必须报错，不能当成重压成功
    orig, opened = pq.ParquetFile, []

    def reversed_rows(t):
        return t.set_column(0, 'a', t.column(0).take(list(range(t.num_rows - 1, -1, -1))))

    def fake(path, *a, **k):
        f = orig(path, *a, **k)
        opened.append(path)
        if Path(path) == src:
            real = f.read_row_group
            f.read_row_group = lambda i, *x, **y: reversed_rows(real(i, *x, **y))
        return f
    pq.ParquetFile = fake
    try:
        with pytest.raises(AssertionError):
            rc.rewrite(src, dst)
    finally:
        pq.ParquetFile = orig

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


def test_remote_superset_counts_as_done(root):
    """远端只有超集（dte45、更宽时间窗，或超集的 .nodata）也算完成；更小的 dte、别的端点、没盖住的月份不算。"""
    jobs, _, err = R.plan(QUOTE)                         # QQQ:10 0930-1600，2016-01、2016-02
    assert err is None and len(jobs) == 2
    j1, j2 = jobs
    d1, d2 = (cloud.rel(j.path).rpartition('/')[0] for j in jobs)
    sup1 = f'{d1}/QQQ_quote_1m_0930-1615_dte45_201601.parquet'
    sup2 = f'{d2}/QQQ_quote_1m_0930-1615_dte45_201602.nodata'
    by_dir = T.index_dirs([sup1, sup2])
    assert cloud._remote_done(j1, by_dir) and cloud._remote_done(j2, by_dir)
    # 不是超集：dte 更小、别的端点（trade_quote）、别的月份
    for other in (f'{d1}/QQQ_quote_1m_0930-1615_dte5_201601.parquet',
                  f'{d1}/QQQ_tq_0930-1615_dteNone_201601.parquet',
                  f'{d1}/QQQ_quote_1m_0930-1615_dte45_201602.parquet'):
        assert not cloud._remote_done(j1, T.index_dirs([other])), other
    # 本块自己的月文件照旧算
    assert cloud._remote_done(j1, T.index_dirs([cloud.rel(j1.path)]))


def test_skip_remote_drops_blocks_covered_by_superset(root, tmp_path):
    """thetadl --skip-remote 也认超集：清单里只有 dte45 的月文件时，dte10 的块不下载。"""
    jobs, _, err = R.plan(QUOTE)
    assert err is None
    skip = tmp_path / 'skip.txt'
    skip.write_text('\n'.join(f"{cloud.rel(j.path).rpartition('/')[0]}/QQQ_quote_1m_0930-1615_dte45_"
                              f"{j.a:%Y%m}.parquet" for j in jobs), encoding='utf-8')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        T.main([*QUOTE, '--cache', str(root), '--plan', '--skip-remote', str(skip)])
    assert '2 块远端已有' in out.getvalue()


def test_remote_year_file_covers_month_eod(root):
    """EOD 的年区间文件盖住月块（月文件并进年文件后远端月文件删掉，也不重下）。"""
    jobs, _, err = R.plan(['option-eod', 'QQQ:120', '--tier', 'standard', '--start', '2016-01-01', '--end', '2016-02-29'])
    assert err is None and len(jobs) == 2
    d = cloud.rel(jobs[0].path).rpartition('/')[0]
    by_dir = T.index_dirs([f'{d}/QQQ_eod_dte120_201601-201612.parquet'])
    assert all(cloud._remote_done(j, by_dir) for j in jobs)


def _bucket(root, monkeypatch):
    """上传测试用的假 bucket：远端放在 root 旁边的 bucket/ 目录，路径带 extra/ 前缀。"""
    return FakeBucket(root.parent / 'bucket').install(monkeypatch)


def test_upload_pass_frees_verified_intraday_only(root, monkeypatch):
    quote = 'option_quote_1m/underlying=QQQ/year=2016/month=1/QQQ_a.parquet'
    eod = 'option_eod/underlying=QQQ/year=2016/QQQ_eod.parquet'
    bad = 'option_quote_1m/underlying=QQQ/year=2016/month=2/QQQ_b.parquet'
    for rel, n in ((quote, 10), (eod, 20), (bad, 30)):
        _write(root, rel, n)
    _write(root, 'option_quote_1m/underlying=QQQ/year=2016/month=3/QQQ_c.parts/20160301.parquet', 5)
    _write(root, 'option_quote_1m/underlying=QQQ/year=2016/month=3/QQQ_c.tmp', 5)
    bucket = _bucket(root, monkeypatch)
    real = bucket.upload

    def upload(pairs):                      # bad 传上去后远端少 1 字节（核对不上）
        n = real(pairs)
        (bucket.base / R.REMOTE / bad).write_bytes(b'x' * 29)
        return n
    monkeypatch.setattr(R, 'upload', upload)
    regs = []
    monkeypatch.setattr(cloud, 'register', lambda rels, st, intent=False: regs.append((intent, sorted(rels))) or True)
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    st = cloud.State(60)
    known = {}
    assert cloud.upload_pass(known, st) is True          # bad 大小不符，还没核对上
    # 只传待传的文件（.parts、.tmp 不传），整库不列；一次上传、上传前后各查一次这些路径
    assert sorted(p.relative_to(bucket.base / R.REMOTE).as_posix() for p in (bucket.base / R.REMOTE).rglob('*') if p.is_file()) \
        == sorted([quote, eod, bad])
    assert [c[0] for c in bucket.calls] == ['paths_info', 'upload', 'paths_info']
    # 同步前先登记意向（全部待传的盘中 parquet），核对后只登记核对上的；EOD 两步都不登记
    assert regs == [(True, sorted([quote, bad])), (False, [quote])]
    assert not (root / quote).exists()                   # 核对一致的盘中 parquet 删掉
    assert (root / eod).exists() and (root / bad).exists()
    assert (st.up_files, st.freed, st.freed_bytes) == (2, 1, 10)
    assert set(known) == {quote, eod}


def test_push_skips_files_already_up_to_date(root, monkeypatch):
    """远端已有、大小相同、不比本地旧的文件不再传（与 hf sync 同一判据）；本地改过的才传。"""
    import os
    eod = 'option_eod/underlying=QQQ/year=2016/QQQ_eod.parquet'
    p = _write(root, eod, 20)
    bucket = _bucket(root, monkeypatch)
    assert cloud.push({eod: 20}) == {eod: 20} and bucket.calls[1] == ('upload', 1)
    bucket.calls.clear()
    assert cloud.push({eod: 20}) == {eod: 20} and [c[0] for c in bucket.calls] == ['paths_info']   # 不再传
    p.write_bytes(b'y' * 20)
    os.utime(p, (p.stat().st_atime + 60, p.stat().st_mtime + 60))
    bucket.calls.clear()
    cloud.push({eod: 20})
    assert ('upload', 1) in bucket.calls and (bucket.base / R.REMOTE / eod).read_bytes() == b'y' * 20


def test_upload_failure_counts_and_keeps_files(root, monkeypatch):
    quote = 'option_quote_1m/underlying=QQQ/year=2016/month=1/QQQ_a.parquet'
    _write(root, quote, 10)
    _bucket(root, monkeypatch)

    def boom(pairs):
        raise RuntimeError('Rate limited: 429 Too Many Requests')
    monkeypatch.setattr(R, 'upload', boom)
    monkeypatch.setattr(cloud, 'register', lambda rels, st, intent=False: True)
    st, known = cloud.State(60), {}
    assert cloud.upload_pass(known, st) is True and st.sync_fail == 1 and (root / quote).exists() and known == {}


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
    st.diag, st.recent = 'CPU 95% / 4 核 · 在下 3 块（日分片 1.2 GB）', ['SPY 2026-10 32.9M行 120s']
    st.sdk = '诊断 5m：SDK 调用 600 次（失败 0）· 槽占用 98% · 每次 1.96s'
    line, md = cloud.render(st, 8.1, 0.5, 80, 1.2)
    assert 'CPU 95%' in line and '在下 3 块' in md and '32.9M行' in md and 'SDK：诊断 5m' in md
    assert 'B1-1' in line and '45/189 块' in line and '█' in line and 'ETA' in line
    assert md.startswith(cloud.MARK) and '| B1-2 |' in md


def test_render_script_step_shows_its_own_progress(root):
    """占位批（排名单、补 12 月）只算 1 块：评论里写它在做什么和它最近一行进度，不显示成「0/1 块」（2026-12-19 用户看不懂）。"""
    st = cloud.State(3600)
    st.batches = {'B11-0': [0, 1, '排名单中', 0.0]}
    st.current, st.step = 'B11-0', '重排扩池名单（不是下载）'
    st.step_line = '抽样日 2/11 2016-12-14 代码 3000/6100：有成交 1800，失败 0，已用 9 分钟，这天还要约 9 分钟'
    line, md = cloud.render(st, 1.0, 0.1, 80, 0.0)
    cur = next(x for x in md.splitlines() if x.startswith('**当前**'))
    assert cur.startswith('**当前** B11-0 重排扩池名单（不是下载）：抽样日 2/11') and '0/1 块' not in cur
    st.step = ''
    assert '0/1 块' in next(x for x in cloud.render(st, 1.0, 0.1, 80, 0.0)[1].splitlines() if x.startswith('**当前**'))


def test_register_failure_keeps_local_files(root, monkeypatch):
    quote = 'option_quote_1m/underlying=QQQ/year=2016/month=1/QQQ_a.parquet'
    _write(root, quote, 10)
    bucket = _bucket(root, monkeypatch)
    monkeypatch.setattr(cloud, 'register', lambda rels, st, intent=False: intent)   # 意向登记成功，哈希登记失败
    st, known = cloud.State(60), {}
    assert cloud.upload_pass(known, st) is True
    assert ('upload', 1) in bucket.calls and (root / quote).exists() and known == {} and st.freed == 0


def test_intent_registered_once_and_failure_blocks_sync(root, monkeypatch):
    """两阶段登记：意向没登记上就整轮不同步（上传过的 zstd 3 文件一定先有意向）；登记过的意向不重复登记。"""
    quote = 'option_quote_1m/underlying=QQQ/year=2016/month=1/QQQ_a.parquet'
    _write(root, quote, 10)
    bucket = _bucket(root, monkeypatch)
    regs = []
    monkeypatch.setattr(cloud, 'register', lambda rels, st, intent=False: False)
    st = cloud.State(60)
    assert cloud.upload_pass({}, st) is True and bucket.calls == [] and cloud.INTENTS == set()
    monkeypatch.setattr(cloud, 'register', lambda rels, st, intent=False: regs.append((intent, sorted(rels))) or intent)
    cloud.upload_pass({}, st)
    cloud.upload_pass({}, st)
    assert regs == [(True, [quote]), (False, [quote]), (False, [quote])]           # 第二轮不再登记意向
    assert [c for c in bucket.calls if c[0] == 'upload'] == [('upload', 1)]        # 远端已一致：第二轮不重传


# ------------------------------------------------------------------ recompress.py

_rspec = importlib.util.spec_from_file_location('theta_recompress', HERE / 'recompress.py')
rc = importlib.util.module_from_spec(_rspec)
sys.modules[_rspec.name] = rc
_rspec.loader.exec_module(rc)


class FakeBucket:
    """把 hf://buckets/<bucket>/<path> 映射到本地目录；list 返回 size 与内容 md5 当 xet_hash。"""

    def __init__(self, base: Path):
        self.base = base
        self.calls = []          # 进程内 API 调用（paths_info / upload / fetch）各记一次，用来数请求次数

    def path(self, uri: str) -> Path:
        return self.base / uri.split('hf://buckets/', 1)[1].split('/', 2)[2]

    def paths_info(self, paths):
        import hashlib
        paths = sorted(set(paths))
        self.calls.append(('paths_info', len(paths)))
        return {k: ((p := self.base / k).stat().st_size, hashlib.md5(p.read_bytes()).hexdigest(), p.stat().st_mtime)
                for k in paths if (self.base / k).is_file()}

    def upload(self, pairs):
        import shutil as sh
        pairs = list(pairs)
        if pairs:
            self.calls.append(('upload', len(pairs)))
        for a, b in pairs:
            d = self.base / b
            d.parent.mkdir(parents=True, exist_ok=True)
            sh.copyfile(a, d)
        return len(pairs)

    def fetch(self, pairs):
        import shutil as sh
        pairs = list(pairs)
        self.calls.append(('fetch', len(pairs)))
        for a, b in pairs:
            if (self.base / a).is_file():
                Path(b).parent.mkdir(parents=True, exist_ok=True)
                sh.copyfile(self.base / a, b)

    def install(self, monkeypatch):
        monkeypatch.setattr(R, 'hf', self)
        monkeypatch.setattr(R, 'paths_info', self.paths_info)
        monkeypatch.setattr(R, 'upload', self.upload)
        monkeypatch.setattr(R, 'fetch', self.fetch)
        return self

    def __call__(self, args):
        import hashlib
        import json
        import shutil as sh
        op = args[3]
        if op == 'cp':
            src, dst = args[4], args[5]
            s = self.path(src) if src.startswith('hf://') else Path(src)
            d = self.path(dst) if dst.startswith('hf://') else Path(dst)
            d.parent.mkdir(parents=True, exist_ok=True)
            sh.copyfile(s, d)
            return ''
        if op == 'list':
            prefix = self.base / args[4].split('/', 2)[2]
            out = [{'type': 'file', 'path': p.relative_to(self.base).as_posix(), 'size': p.stat().st_size,
                    'xet_hash': hashlib.md5(p.read_bytes()).hexdigest()}
                   for p in (prefix.rglob('*') if prefix.is_dir() else []) if p.is_file()]
            return json.dumps(out)
        raise AssertionError(args)


def test_recompress_rewrites_zstd3_to_19_and_drops_out(tmp_path, monkeypatch):
    import polars as pl
    import pyarrow.parquet as pq
    from concurrent.futures import ThreadPoolExecutor
    bucket = FakeBucket(tmp_path / 'bucket').install(monkeypatch)
    monkeypatch.setattr(rc, 'WORK', tmp_path / 'work')
    rels = [f'option_trade_quote/underlying=SPY/year=2026/month={m}/SPY_tq.parquet' for m in (10, 11)]
    df = pl.DataFrame({'a': list(range(5000)), 'b': [float('nan'), 1.5] * 2500, 'c': ['x', None] * 2500})
    for rel in rels:
        remote = bucket.base / 'extra' / rel
        remote.parent.mkdir(parents=True)
        df.write_parquet(remote, compression='zstd', compression_level=3)
    h3 = bucket.paths_info([f'extra/{rels[0]}'])[f'extra/{rels[0]}'][1]
    reg = {rels[0]: h3, rels[1]: 'stale-hash', 'option_trade_quote/underlying=SPY/gone.parquet': 'x'}
    todo = rc.pending(reg, 0, 1)
    assert [t[:2] for t in todo] == [(rels[0], h3)]                 # 哈希和登记不一致、远端没有的都不进待办
    bucket.calls.clear()
    with ThreadPoolExecutor(2) as ex, contextlib.redirect_stdout(io.StringIO()):
        lines = rc.one_group([*todo, (rels[1], 'stale-hash', 1)], ex)
    assert lines[0].startswith('跳过') and rels[1] in lines[0] and '不覆盖' in lines[0]
    assert lines[1].startswith('ok') and rels[0] in lines[1]
    # 一组两个文件：一次下载、一次查哈希、一次上传、一次核对
    assert [c[0] for c in bucket.calls] == ['fetch', 'paths_info', 'upload', 'paths_info']
    remote = bucket.base / 'extra' / rels[0]
    pl.testing.assert_frame_equal(pl.read_parquet(remote), df, check_exact=True)
    assert pq.ParquetFile(remote).metadata.row_group(0).column(0).compression == 'ZSTD'
    assert pq.ParquetFile(bucket.base / 'extra' / rels[1]).metadata.num_rows == 5000   # 没覆盖
    assert rc.pending(reg, 0, 1) == []                               # 哈希变了，自然出列
    assert sum(len(rc.pending({f'{rels[0]}{i}': 'h' for i in range(40)}, s, 4)) for s in range(4)) == 0
    assert not list((tmp_path / 'work' / 'f').rglob('*.parquet'))    # 本地文件都清掉


def test_recompress_groups_cap_count_and_bytes():
    todo = [(f'f{i}', 'h', s) for i, s in enumerate([5, 5, 5, 20, 1, 1, 1])]
    assert [[t[0] for t in g] for g in rc.groups(todo, 2, 12)] == [['f0', 'f1'], ['f2'], ['f3'], ['f4', 'f5'], ['f6']]


def test_zstd_level_only_for_daily_month_files(root, monkeypatch):
    monkeypatch.setattr(T, 'DAILY_ZSTD', 19)
    with contextlib.redirect_stdout(io.StringIO()):
        T.main([*QUOTE, '--cache', str(root), '--plan', '--zstd-level', '3'])
    assert T.DAILY_ZSTD == 3
    seen = []
    monkeypatch.setattr(T, '_atomic_parquet', lambda df, path, comp=T.PARQUET: seen.append(comp['compression_level']))
    jobs, _, _ = R.plan(QUOTE)
    eod = T.Job('option-eod', 'QQQ', jobs[0].a, jobs[0].b, root / 'e.parquet', {'max_dte': 7})
    import polars as pl
    T._store(jobs[0], pl.DataFrame({'x': [1]}))
    T._store(eod, pl.DataFrame({'x': [1]}))
    assert seen == [3, 19]


def test_probe_posts_summary_and_survives_timeout(monkeypatch):
    out = '\n'.join(['QQQ 2024-06-12：120 个', *[f'  A #{i} 1.50s 48602行' for i in range(50)],
                     '== A 逐行权价 1s 4并发：50 次', '全程诊断（SDK 计量）：诊断 1m'])
    posted = []
    monkeypatch.setattr(cloud, 'log_append', posted.append)       # 测速结果追加到记录评论，不另发评论
    monkeypatch.setattr(cloud.subprocess, 'run', lambda *a, **k: type('R', (), {'stdout': out})())
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.probe(report=True)
    body = posted[0]
    assert '== A 逐行权价' in body and '全程诊断' in body and '  A #39 ' in body and '  A #40 ' not in body

    def slow(*a, **k):
        raise cloud.subprocess.TimeoutExpired('probe', 360, output=b'QQQ head\n  A #0 1.0s')
    monkeypatch.setattr(cloud.subprocess, 'run', slow)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.probe(report=True)
    assert 'QQQ head' in posted[1] and '超过 360s，已停' in posted[1]


def test_restore_parts_skips_months_done_remote(root, monkeypatch):
    a = 'option_quoteb_1s/underlying=QQQ/year=2026/month=10/QQQ_x_202610.parts'
    b = 'option_quoteb_1s/underlying=QQQ/year=2026/month=9/QQQ_x_202609.parts'

    def fake_hf(args):
        assert args[:4] == ['uvx', 'hf', 'buckets', 'sync'] and args[4].endswith('/' + cloud.PARTS)
        stash = Path(args[5])
        for r in (a, b):
            _write(stash, f'{r}/abc123/20261001_20261001.parquet', 5)
        return ''
    monkeypatch.setattr(R, 'hf', fake_hf)
    st = cloud.State(60)
    remote = {b[:-len('.parts')] + '.parquet': 9}
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.restore_parts(remote, st) == 1
    assert (root / a / 'abc123' / '20261001_20261001.parquet').exists()
    assert not (root / b).exists() and not cloud._stash().exists()

    def broken(args):
        raise RuntimeError('404')
    monkeypatch.setattr(R, 'hf', broken)
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.restore_parts(remote, st) == -1


def test_stash_parts_mirrors_with_delete_only_when_clean(root, monkeypatch):
    part = 'option_quoteb_1s/underlying=QQQ/year=2026/month=10/QQQ_x_202610.parts/abc123/20261001_20261001.parquet'
    _write(root, part, 5)
    _write(root, 'option_quoteb_1s/underlying=QQQ/year=2026/month=8/QQQ_x_202608.parquet', 7)   # 写完的月文件不动
    calls = []

    def fake_hf(args):
        calls.append(args)
        assert (Path(args[4]) / part).exists()        # 推送时分片已在暂存目录
        return ''
    monkeypatch.setattr(R, 'hf', fake_hf)
    st = cloud.State(60)
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.stash_parts(st, clean=True) == 1
    assert calls[0][5].endswith('/' + cloud.PARTS) and '--delete' in calls[0] and '*.tmp' in calls[0]
    assert not (root / part).exists() and (root / 'option_quoteb_1s/underlying=QQQ/year=2026/month=8/QQQ_x_202608.parquet').exists()
    _write(root, part, 5)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.stash_parts(st, clean=False)
    assert '--delete' not in calls[1]


def test_checkpoint_parts_pushes_links_and_keeps_originals(root, monkeypatch):
    part = 'option_quoteb_1s/underlying=QQQ/year=2026/month=10/QQQ_x_202610.parts/abc123/20261001_20261001.parquet'
    tmp = part.replace('.parquet', '.parquet.tmp')
    _write(root, part, 5)
    _write(root, tmp, 3)
    seen = []

    def fake_hf(args):
        assert args[5].endswith('/' + cloud.PARTS) and '--delete' not in args
        link = Path(args[4])
        seen.append(((link / part).exists(), (link / tmp).exists()))
        return ''
    monkeypatch.setattr(R, 'hf', fake_hf)
    st = cloud.State(60)
    assert cloud.checkpoint_parts(st) == 1
    assert seen == [(True, False)] and st.parts_saved is not None
    assert (root / part).exists() and not (root.parent / 'parts_link').exists()

    def broken(args):
        raise RuntimeError('network')
    monkeypatch.setattr(R, 'hf', broken)
    st2 = cloud.State(60)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        assert cloud.checkpoint_parts(st2) == 1
    assert st2.parts_saved is None and 'WARN 中途推送日分片失败' in out.getvalue() and (root / part).exists()


@pytest.mark.parametrize('local, pushes', [(False, True), (True, False)])
def test_uploader_checkpoints_parts_only_on_actions(root, monkeypatch, local, pushes):
    """--local：下载机盘留着，日分片不中途推 _parts；Actions 上照旧每 PARTS_EVERY 推。"""
    st = cloud.State(60)
    calls, pushed = [], []

    def fake_pass(known, s):
        calls.append(1)
        if len(calls) >= 2:
            s.dl_done.set()
        return False
    monkeypatch.setattr(cloud, 'upload_pass', fake_pass)
    monkeypatch.setattr(cloud, 'checkpoint_parts', lambda s: pushed.append(1) or 0)
    monkeypatch.setattr(cloud, 'SYNC_EVERY', 0.01)
    monkeypatch.setattr(cloud, 'PARTS_EVERY', 0)
    monkeypatch.setattr(cloud, 'LOCAL', local)
    cloud.uploader(st)
    assert bool(pushed) is pushes
    assert cloud.src() == ('本机' if local else 'Actions')


def test_hf_timeout_raises_runtime_error(monkeypatch):
    """代理下 hf 卡住：超过 THETA_HF_TIMEOUT 抛 RuntimeError（调用方按失败处理、下一轮重试），不无限挂着。"""
    monkeypatch.setenv('THETA_HF_TIMEOUT', '0.5')
    with pytest.raises(RuntimeError, match='超过'):
        R.hf([sys.executable, '-c', 'import time; time.sleep(5)'])


def test_clear_remote_parts_syncs_empty_dir_with_delete(root, monkeypatch):
    """--local 拉回后清空 bucket _parts：空目录 sync --delete；失败只告警不抛。"""
    seen = []

    def fake_hf(args):
        src = Path(args[4])
        seen.append((args[5], '--delete' in args, src.is_dir() and not any(src.iterdir())))
        return ''
    monkeypatch.setattr(R, 'hf', fake_hf)
    st = cloud.State(60)
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.clear_remote_parts(st) is True
    assert seen == [(f'hf://buckets/{R.BUCKET}/{cloud.PARTS}', True, True)]
    assert not (root.parent / 'parts_empty').exists()

    def broken(args):
        raise RuntimeError('network')
    monkeypatch.setattr(R, 'hf', broken)
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.clear_remote_parts(st) is False
    assert st.errors and '清空' in st.errors[-1]


def test_log_append_creates_then_appends_and_trims(monkeypatch):
    """记录评论：没有就新建；有就追加到同一条（PATCH），不另发；超过 LOG_LIMIT 从最早的内容截掉。"""
    store, calls = {}, []

    def fake_gh(*args, body=None):
        calls.append(args[:2])
        if args[0] == '-X':
            store['body'] = body
            return ''
        if args[0].endswith('/comments') and '--jq' in args:
            return '42' if 'body' in store else ''
        return store.get('body', '')
    monkeypatch.setattr(cloud, 'gh', fake_gh)
    monkeypatch.setattr(cloud, 'comment_new', lambda body: store.__setitem__('body', body) or '42')
    cloud.log_append('- 第一条')
    assert store['body'].startswith(cloud.LOG_MARK) and store['body'].endswith('- 第一条')
    cloud.log_append('- 第二条')
    assert store['body'].count(cloud.LOG_MARK) == 1 and store['body'].endswith('- 第一条\n\n- 第二条')
    monkeypatch.setattr(cloud, 'LOG_LIMIT', 300)
    cloud.log_append('x' * 250)
    assert len(store['body']) <= 300 and store['body'].startswith(cloud.LOG_MARK) and '- 第一条' not in store['body']


def test_log_append_replace_overwrites_whole_comment(monkeypatch):
    """theta-repair 每轮记录：replace=True 时整条覆盖成最新一轮，不越积越长。"""
    store = {'body': f'{cloud.REPAIR_LOG_MARK}\n### t\n\n[12-12 02:57] 旧\n\n[12-12 02:58] 旧'}

    def fake_gh(*args, body=None):
        if args[0] == '-X':
            store['body'] = body
            return ''
        if args[0].endswith('/comments') and '--jq' in args:
            return '42'
        return store['body']
    monkeypatch.setattr(cloud, 'gh', fake_gh)
    for line in ('[12-12 04:10] 第一轮', '[12-12 04:11] 第二轮'):
        cloud.log_append(line, cloud.REPAIR_LOG_MARK, 't', replace=True)
    assert store['body'] == f'{cloud.REPAIR_LOG_MARK}\n### t\n\n[12-12 04:11] 第二轮'


def test_batch_already_complete_remote_is_not_logged(root, monkeypatch):
    """远端早已齐全、本轮没起 thetadl 的批（如 B0-4 拉回 OI 后无事可做）：状态记完成，但不写「下载完成」记录。"""
    rows = [('Q-1', 'X', QUOTE)]
    jobs, _, err = R.plan(QUOTE)
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {j.path.relative_to(root).as_posix(): 1 for j in jobs})
    monkeypatch.setattr(cloud, 'run_thetadl', _no_net)
    logged = []
    monkeypatch.setattr(cloud, 'log_append', logged.append)
    st = cloud.State(60)
    st.batches['Q-1'] = [0, len(jobs), '待下', 1.0]
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'Q-1': (jobs, None)}, st, report=True)
    assert st.batches['Q-1'][2] == '完成' and logged == []


def test_recompress_adopts_intent_only_files(tmp_path, monkeypatch):
    """只有意向、远端已有的文件（取消卡在上传与登记哈希之间）：补登记远端当前哈希进 META，进待办；远端没有的意向忽略。"""
    import polars as pl
    bucket = FakeBucket(tmp_path / 'bucket').install(monkeypatch)
    monkeypatch.setattr(rc, 'WORK', tmp_path / 'work')
    rel = 'option_quote_1m/underlying=BAC/year=2019/month=04/BAC_q.parquet'
    gone = 'option_quote_1m/underlying=BAC/year=2019/month=05/BAC_q.parquet'
    remote = bucket.base / 'extra' / rel
    remote.parent.mkdir(parents=True)
    pl.DataFrame({'a': [1, 2, 3]}).write_parquet(remote, compression='zstd', compression_level=3)
    with contextlib.redirect_stdout(io.StringIO()):
        todo = rc.pending({}, 0, 1, {rel, gone})
    assert [k for k, _, _ in todo] == [rel]
    adopted = list((bucket.base / cloud.META).glob('recompress-adopt-*.tsv'))
    assert len(adopted) == 1 and adopted[0].read_text(encoding='utf-8') == f'{rel}\t{todo[0][1]}\n'


def test_registered_splits_hashes_and_intents(tmp_path, monkeypatch):
    """登记表解析：有哈希的进 reg；只有意向、且从没登记过哈希的进 intents。"""
    monkeypatch.setattr(rc, 'WORK', tmp_path / 'work')

    def fake_sync(args):
        meta = Path(args[5])
        (meta / 'a-intent.tsv').write_text('p1\t\np2\t\n', encoding='utf-8')
        (meta / 'b.tsv').write_text('p1\th1\n', encoding='utf-8')
        return ''
    monkeypatch.setattr(R, 'hf', fake_sync)
    reg, intents = rc.registered()
    assert reg == {'p1': 'h1'} and intents == {'p2'}


class _Proc:
    """guard 用的假子进程：terminate 后 poll 返回码。"""
    pid = 100

    def __init__(self):
        self.rc, self.terminated = None, 0

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated += 1
        self.rc = -15

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        self.rc = -9


def _guard_once(st, monkeypatch, avail, rows):
    """跑 guard 一轮：wait 第一次返回 False（检查一次），第二次返回 True（退出）。"""
    monkeypatch.setattr(cloud, 'mem_gb', lambda: (avail, 16.0))
    monkeypatch.setattr(cloud, 'procs', lambda: rows)
    ticks = iter([False, True])
    monkeypatch.setattr(st.dl_done, 'wait', lambda t=None: next(ticks))
    cloud.guard(st, every=0)


DL_BIG = [(1, 0, 'cloud', 0.3), (100, 1, 'python3', 9.0), (101, 100, 'x', 1.0), (200, 1, 'hf', 2.0)]
HF_BIG = [(1, 0, 'cloud', 0.3), (100, 1, 'python3', 2.0), (200, 1, 'hf', 9.0)]


@pytest.mark.parametrize('avail, age, last, paused, rows, kill, kind', [
    (1.0, 600, 0, False, DL_BIG, True, '内存'),     # 内存低、下载子进程（含子孙 10G）最大：杀
    (1.0, 600, 0, False, HF_BIG, False, None),     # 内存低、但 hf 最大：不杀，只告警
    (1.0, 600, 0, False, [], True, '内存'),         # 没有进程明细（非 Linux）：照旧杀
    (1.0, 10, 0, False, DL_BIG, False, None),      # 刚重启 60 秒内：不杀
    (8.0, 2000, 1000, False, [], True, '卡住'),     # 1000 秒没输出：杀
    (8.0, 2000, 100, False, [], False, None),       # 正常
    (8.0, 2000, 1000, True, [], False, None),       # 磁盘保护暂停中：不算卡住
])
def test_guard_restarts_on_low_memory_or_stall(monkeypatch, avail, age, last, paused, rows, kill, kind):
    st = cloud.State(3600)
    p, now = _Proc(), cloud.time.time()
    st.proc, st.proc_t0, st.proc_last, st.paused = p, now - age, now - last, paused
    _guard_once(st, monkeypatch, avail, rows)
    assert p.terminated == (1 if kill else 0)
    assert st.restarts == {'内存': int(kind == '内存'), '卡住': int(kind == '卡住')}
    if rows is HF_BIG:
        assert any('最大的不是下载子进程' in e and 'hf 9.0G' in e for e in st.errors)
    if paused:
        assert now - st.proc_last < 5


def test_hogs_groups_thetadl_tree():
    assert cloud.hogs(DL_BIG, 100) == {'cloud': 0.3, 'thetadl': 10.0, 'hf': 2.0}


def _sweep_env(monkeypatch, sweep):
    """repair_sweep 的假环境：huggingface_hub、repair、client 都换成假的，收集追加到 issue 记录评论的行。"""
    import types
    posted = []
    monkeypatch.setattr(cloud, '_hf_lib', lambda: None)
    monkeypatch.setitem(sys.modules, 'huggingface_hub', types.SimpleNamespace(HfApi=lambda: None))
    monkeypatch.setitem(sys.modules, 'repair', types.SimpleNamespace(sweep=sweep))
    monkeypatch.setattr(T, 'make_client', lambda tier: None)
    monkeypatch.setattr(cloud, 'log_append', posted.append)
    return posted


def test_repair_sweep_posts_errors_even_without_fixes(monkeypatch):
    """插空补缺：没补到但有探测出错 / 文件尾读不出时也要发到记录评论，并分开报无数据与出错。"""
    res = dict(out=[], done=0, left=57, nodata=50, probe_err=['QQQ_x.parquet 2019-08-28：transient Stream removed'],
               tail_err=[], fix_err=[], skipped=6, save_err=None)
    posted = _sweep_env(monkeypatch, lambda *a, **k: res)
    cloud.repair_sweep(report=True)
    assert len(posted) == 1
    line = posted[0]
    assert '服务端仍无数据 50' in line and '探测出错 1' in line and '超时没探测或没修 6' in line and 'Stream removed' in line


def test_repair_sweep_quiet_when_only_nodata(monkeypatch):
    """全是服务端无数据（正常情况）不刷记录评论。"""
    res = dict(out=[], done=0, left=57, nodata=57, probe_err=[], tail_err=[], fix_err=[], skipped=0, save_err=None)
    posted = _sweep_env(monkeypatch, lambda *a, **k: res)
    cloud.repair_sweep(report=True)
    assert posted == []


def test_repair_sweep_crash_is_posted(monkeypatch):
    """插空补缺整体出异常：照样不挡下载，但要发到记录评论，不能只在 Actions 日志里。"""
    def boom(*a, **k):
        raise RuntimeError('bucket 503')
    posted = _sweep_env(monkeypatch, boom)
    cloud.repair_sweep(report=True)
    assert len(posted) == 1 and '出错' in posted[0] and 'bucket 503' in posted[0]


def test_prune_superseded_deletes_only_covered_remote_files(monkeypatch):
    """EOD / OI 并进更长的年文件并核对上远端后，同目录同规格、区间被它完全盖住的远端旧文件一次删掉（同步只增不删）；
    别的规格、没盖住的、盘中数据集、.nodata 盖有数据的都不动。2026-12-08 用户同意（B7 把 2026-11 并进 2026 年文件）。"""
    d = 'option_eod/underlying=QQQ/year=2026'
    new = f'{d}/QQQ_eod_dte120_202601-202611.parquet'
    old, month = f'{d}/QQQ_eod_dte120_202601-202610.parquet', f'{d}/QQQ_eod_dte120_202611.parquet'
    other = f'{d}/QQQ_put_eod_dte45_202601-202610.parquet'
    oi_new = 'option_oi/underlying=SPY/year=2026/SPY_oi_dte120_202601-202611.nodata'
    oi_data = 'option_oi/underlying=SPY/year=2026/SPY_oi_dte120_202601-202610.parquet'
    q = 'option_quote_1m/underlying=QQQ/year=2026/month=11/QQQ_quote_1m_0930-1615_dte45_202611.parquet'
    remote = {k: 1 for k in (new, old, month, other, oi_new, oi_data, q)}
    deleted, posted = [], []

    class Api:
        def batch_bucket_files(self, bucket, delete):
            deleted.append((bucket, sorted(delete)))
    monkeypatch.setattr(cloud, '_bucket_api', lambda: Api())
    monkeypatch.setattr(cloud, 'log_append', posted.append)
    monkeypatch.setattr(cloud, 'REPORT', True)
    st = cloud.State(60)
    gone = cloud.prune_superseded({new: 1, oi_new: 0, q: 1}, remote, st)
    assert gone == sorted([old, month])
    assert deleted == [(R.BUCKET, sorted(f'{R.REMOTE}/{k}' for k in (old, month)))]
    assert posted and '删掉被覆盖的旧文件 2 个' in posted[0]
    assert cloud.prune_superseded({q: 1}, remote, st) == [] and len(deleted) == 1   # 没有可删的不调 API


def test_covered_months_deleted_remote_are_never_uploaded_back(root, monkeypatch):
    """12-18 查明的残留来源：拉回 EOD 目录时年文件先到本地、旧月文件后到。上传线程先核对上年文件、删了远端旧月文件，
    下一遍扫到本地后到的旧月文件，远端「没有」就又传了回去（7,177 个，上传时间全部晚于年文件）。
    现在本地被盖住的文件直接删，永远不进待传。"""
    d = 'option_eod/underlying=SPXW/year=2019'
    year = f'{d}/SPXW_eod_dte3650_201901-201912.parquet'
    months = [f'{d}/SPXW_eod_dte3650_2019{m:02d}.parquet' for m in (1, 2)]
    bucket = _bucket(root, monkeypatch)
    for k, n in ((year, 30), (months[0], 10), (months[1], 12)):
        _write(bucket.base / R.REMOTE, k, n)
    _write(root, year, 30)                                   # 拉回还没拉完：本地先只有年文件

    class Api:
        def batch_bucket_files(self, b, delete):
            for x in delete:
                (bucket.base / x).unlink()
    monkeypatch.setattr(cloud, '_bucket_api', lambda: Api())
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {k: 1 for k in (year, *months)
                                                             if (bucket.base / R.REMOTE / k).exists()})
    monkeypatch.setattr(cloud, 'REPORT', False)
    st, known = cloud.State(60), {}
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.upload_pass(known, st)
    assert not any((bucket.base / R.REMOTE / k).exists() for k in months)   # 远端旧月文件删了
    for k, n in ((months[0], 10), (months[1], 12)):
        _write(root, k, n)                                   # 拉回的旧月文件随后落到本地
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.upload_pass(known, st)
    assert not any((bucket.base / R.REMOTE / k).exists() for k in months)   # 没被传回去
    assert not any((root / k).exists() for k in months) and (root / year).exists()
    assert ('upload', 2) not in bucket.calls


def test_drop_local_superseded_keeps_uncovered_and_nodata_rules(root):
    d = 'option_oi/underlying=QQQ/year=2026'
    keep = [f'{d}/QQQ_oi_dte120_202601-202610.parquet', f'{d}/QQQ_oi_dte120_202612.parquet',
            f'{d}/QQQ_put_oi_dte45_202603.parquet',
            'option_quote_1m/underlying=QQQ/year=2026/month=3/QQQ_quote_1m_0930-1615_dte45_202603.parquet']
    nodata = f'{d}/QQQ_oi_dte45_202601-202612.nodata'
    data = f'{d}/QQQ_oi_dte45_202605.parquet'                # .nodata 不盖有数据的
    gone = [f'{d}/QQQ_oi_dte120_202603.parquet', f'{d}/QQQ_oi_dte45_202606.nodata']
    for k in (*keep, nodata, data, *gone):
        _write(root, k, 3)
    assert cloud.drop_local_superseded(cloud.scan()) == set(gone)
    assert all((root / k).exists() for k in (*keep, nodata, data)) and not any((root / k).exists() for k in gone)


def test_prune_superseded_failure_is_reported_not_raised(monkeypatch):
    d = 'option_oi/underlying=QQQ/year=2026'
    new, old = f'{d}/QQQ_oi_dte120_202601-202611.parquet', f'{d}/QQQ_oi_dte120_202601-202610.parquet'

    class Api:
        def batch_bucket_files(self, bucket, delete):
            raise RuntimeError('403 forbidden')
    monkeypatch.setattr(cloud, '_bucket_api', lambda: Api())
    st = cloud.State(60)
    assert cloud.prune_superseded({new: 1}, {new: 1, old: 1}, st) == []
    assert st.errors and '删除被覆盖的旧文件失败' in st.errors[-1] and '403' in st.errors[-1]


def test_repair_round_reports_like_queue(tmp_path, monkeypatch):
    """theta-repair 一轮：开跑就写状态评论、跑的时候每 TICK 秒原地改（含进度条与正在处理的）、收尾写小结；
    每轮一行追加到 theta-repair 记录评论（不混进下载队列的记录）；left / fixed 写进 GITHUB_OUTPUT。"""
    import time
    import types
    sent, logged = [], []
    prog = {'round_t0': time.time(), 'round_budget': 900, 'phase': '部分缺失', 'step': '逐合约', 'total': 4, 'done': 1,
            'fixed': 2, 'current': 'QQQ_x.parquet（3 条）', 'recent': ['09:00:00 GAPS x']}

    def sweep(api, client, log, budget_s):
        time.sleep(0.25)                                   # 让 tick 线程至少更新一次
        return {'out': [{'rel': 'a/b/QQQ_m.parquet', 'status': '已补并上传', 'fixed': ['2022-08-01']}], 'done': 1,
                'nodata': 5, 'skipped': 0, 'probe_err': [], 'tail_err': [], 'fix_err': [], 'save_err': None,
                'days_left': 640, 'left': 640 + 2370,
                'gaps': {'files': 3, 'fixed': 10, 'left': 2370, 'err': ['x.parquet：出错 OSError']}}
    fake = types.SimpleNamespace(sweep=sweep, progress=lambda: dict(prog))
    monkeypatch.setitem(sys.modules, 'repair', fake)
    monkeypatch.setattr(cloud, '_hf_lib', lambda: None)
    monkeypatch.setattr(cloud.T, 'make_client', lambda tier: object())
    monkeypatch.setattr(cloud, 'TICK', 0.05)
    monkeypatch.setattr(cloud, 'status_comment', lambda mark=cloud.MARK: '77' if mark == cloud.REPAIR_MARK else 'WRONG')
    monkeypatch.setattr(cloud, 'gh', lambda *a, body=None: sent.append((a, body)) or '')
    monkeypatch.setattr(cloud, 'log_append', lambda s, mark=cloud.LOG_MARK, title='', replace=False: logged.append((s, mark, replace)))
    out = tmp_path / 'out.txt'
    monkeypatch.setenv('GITHUB_OUTPUT', str(out))
    monkeypatch.delenv('GITHUB_STEP_SUMMARY', raising=False)
    assert cloud.main(['--repair-round', '900', '--report']) == 0
    bodies = [b for a, b in sent if a[:2] == ('-X', 'PATCH') and a[2].endswith('/comments/77')]
    assert len(bodies) >= 3                                  # 开跑 + 至少一次 tick + 收尾
    assert all(b.startswith(cloud.REPAIR_MARK) for b in bodies)
    assert '正在：QQQ_x.parquet（3 条）' in bodies[1] and '1/4' in bodies[1]
    assert '清单还剩 **2370**' in bodies[-1]
    assert len(logged) == 1 and logged[0][1] == cloud.REPAIR_LOG_MARK and logged[0][2] is True   # 每轮覆盖，不追加
    assert '整天：新补 1（QQQ_m.parquet 2022-08-01）' in logged[0][0] and '补上 10 个合约·日' in logged[0][0]
    assert 'x.parquet：出错 OSError' in logged[0][0]
    assert out.read_text(encoding='utf-8') == 'left=3010\nfixed=11\n'


def test_pool_step_runs_pool_then_ends_round(root, monkeypatch):
    """B11 占位批：起 pool.py（不是 thetadl），排好就本轮收尾，后面的批不跑（下一轮按名单重排）、不写 ALL_DONE。"""
    rows = [('B11-0', 'B11', [cloud.M.POOL_STEP]), ('Q-1', 'X', QUOTE)]
    jobs, _, _ = R.plan(QUOTE)
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    st = cloud.State(60)
    st.batches = {'B11-0': [0, 1, '待排名单', 0.0], 'Q-1': [0, len(jobs), '待下', 1.0]}
    cmds, logged = [], []
    monkeypatch.setattr(cloud, 'run_thetadl', lambda name, args, skip, base, est, st, cmd=None: cmds.append((name, cmd)) or 0)
    monkeypatch.setattr(cloud, 'log_append', logged.append)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'B11-0': ([], None), 'Q-1': (jobs, None)}, st, report=True)
    assert cmds == [('B11-0', [sys.executable, '-B', str(cloud.POOL)])]
    assert st.batches['B11-0'][2] == '完成' and st.batches['Q-1'][2] == '待下' and not st.complete
    assert len(logged) == 1 and 'B11 名单已排好' in logged[0]
    monkeypatch.setattr(cloud, 'run_thetadl', lambda *a, **k: 1)
    st = cloud.State(60)
    st.batches = {'B11-0': [0, 1, '待排名单', 0.0], 'Q-1': [0, len(jobs), '待下', 1.0]}
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'B11-0': ([], None), 'Q-1': (jobs, None)}, st, report=False)
    assert st.batches['B11-0'][2] == '失败' and st.batches['Q-1'][2] == '待下'


def test_overview_marks_pool_step_without_planning(root, monkeypatch):
    rows = [('B11-0', 'B11', [cloud.M.POOL_STEP])]
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    monkeypatch.setattr(cloud, 'restore_parts', lambda remote, st: 0)
    st = cloud.State(60)
    plans = cloud.overview(rows, st)
    assert plans == {'B11-0': ([], None)} and st.batches['B11-0'][2] == '待排名单'


def test_resume_repair_reenables_and_dispatches(monkeypatch):
    calls = []
    monkeypatch.setenv('GITHUB_REPOSITORY', 'o/r')
    monkeypatch.setattr(cloud, 'gh', lambda *a, **k: calls.append(a) or '')
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.resume_repair()
    assert calls[0] == ('-X', 'PUT', 'repos/o/r/actions/workflows/theta-repair.yml/enable')
    assert calls[1][:3] == ('-X', 'POST', 'repos/o/r/actions/workflows/theta-repair.yml/dispatches')
    assert 'inputs[chain]=1' in calls[1] and 'ref=main' in calls[1]


def test_pull_pool_without_remote_keeps_placeholder(root, monkeypatch, tmp_path):
    monkeypatch.setattr(cloud.M, 'POOL_FILE', tmp_path / 'pool.json')
    def missing(args):
        raise RuntimeError('404 not found')
    monkeypatch.setattr(R, 'hf', missing)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.pull_pool()
    assert not (tmp_path / 'pool.json').exists()


def test_ensure_tdx_only_upgrades_on_actions(monkeypatch):
    ran = []
    monkeypatch.setattr(cloud.subprocess, 'run', lambda cmd, **k: ran.append(cmd))
    monkeypatch.setattr(cloud.shutil, 'which', lambda name: '/usr/bin/uv')
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    assert not cloud.ensure_tdx('99.0.0') and ran == []
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    from importlib.metadata import version
    assert not cloud.ensure_tdx(version('thetadatadx-py')) and ran == []          # 已是这一版
    with contextlib.redirect_stdout(io.StringIO()):
        assert cloud.ensure_tdx('99.0.0')
    assert ran == [['uv', 'pip', 'install', '-q', '-p', sys.executable, 'thetadatadx-py==99.0.0']]


def test_ref_step_runs_refdata_then_continues(root, monkeypatch, tmp_path):
    """B13 占位批：起 refdata.py（不是 thetadl），完了把汇总写进日志，接着下后面的批；失败标失败、照样往下。"""
    rows = [('B13', 'B13', [cloud.M.REF_STEP]), ('Q-1', 'X', QUOTE)]
    jobs, _, _ = R.plan(QUOTE)
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    monkeypatch.setattr(cloud, 'ref_summary', lambda: '利率没有权限（订阅不够）；分红 60 只有记录、1500 行；拆股服务端无数据')
    st = cloud.State(60)
    st.batches = {'B13': [0, 1, '待下', 0.0], 'Q-1': [0, len(jobs), '完成', 1.0]}
    cmds, logged = [], []
    monkeypatch.setattr(cloud, 'run_thetadl', lambda name, args, skip, base, est, st, cmd=None: cmds.append((name, cmd)) or 0)
    monkeypatch.setattr(cloud, 'log_append', logged.append)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'B13': ([], None), 'Q-1': (jobs, None)}, st, report=True)
    assert cmds == [('B13', [sys.executable, '-B', str(cloud.REF)])]
    assert st.batches['B13'][2] == '完成' and len(logged) == 1 and 'B13 参考数据：利率没有权限' in logged[0]
    monkeypatch.setattr(cloud, 'run_thetadl', lambda name, args, skip, base, est, st, cmd=None: cmds.append((name, cmd)) or 1)
    st = cloud.State(60)
    st.batches = {'B13': [0, 1, '待下', 0.0], 'Q-1': [0, len(jobs), '待下', 1.0]}
    cmds.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'B13': ([], None), 'Q-1': (jobs, None)}, st, report=False)
    assert st.batches['B13'][2] == '失败' and not st.complete
    assert cmds[0][0] == 'B13' and 'Q-1' in [n for n, _ in cmds]        # 失败不挡后面的批


def test_overview_marks_ref_step_without_planning(root, monkeypatch):
    rows = [('B13', 'B13', [cloud.M.REF_STEP])]
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    monkeypatch.setattr(cloud, 'restore_parts', lambda remote, st: 0)
    st = cloud.State(60)
    assert cloud.overview(rows, st) == {'B13': ([], None)} and st.batches['B13'][2] == '待下'


def test_pull_ref_copies_remote_and_drops_b13(root, monkeypatch, tmp_path):
    monkeypatch.setattr(cloud.M, 'REF_FILE', tmp_path / 'ref.json')
    def missing(args):
        raise RuntimeError('404 not found')
    monkeypatch.setattr(R, 'hf', missing)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.pull_ref()
    assert not (tmp_path / 'ref.json').exists()
    assert cloud.M.b13(tmp_path / 'ref.json') == [('B13', 'B13', [cloud.M.REF_STEP])]


def test_dec_step_runs_dec_script(root, monkeypatch):
    rows = [('B15', 'B15', [cloud.M.DEC_STEP])]
    monkeypatch.setattr(cloud, 'remote_index', lambda ds: {})
    monkeypatch.setattr(cloud, 'dec_summary', lambda: '12 月已下到 2026-12-16')
    st = cloud.State(60)
    st.batches = {'B15': [0, 1, '待下', 0.0]}
    cmds, logged = [], []
    monkeypatch.setattr(cloud, 'run_thetadl', lambda name, args, skip, base, est, st, cmd=None: cmds.append((name, cmd)) or 0)
    monkeypatch.setattr(cloud, 'log_append', logged.append)
    waited = []
    monkeypatch.setattr(cloud, 'dec_wait', lambda rows, st, skip, report: waited.append(rows))
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.downloader(rows, {'B15': ([], None)}, st, report=True)
    assert cmds == [('B15', [sys.executable, '-B', str(cloud.DEC)])] and waited == [rows]
    assert st.batches['B15'][2] == '完成' and 'B15 补 12 月：12 月已下到 2026-12-16' in logged[0]


def _dec_env(monkeypatch, tmp_path, state):
    import json
    from datetime import date
    f = tmp_path / 'dec.json'
    if state is not None:
        f.write_text(json.dumps(state), encoding='utf-8')
    monkeypatch.setattr(cloud.M, 'DEC_FILE', f)
    monkeypatch.setattr(cloud.M.b15, '__defaults__', (f,))
    monkeypatch.setattr(cloud.M.dec_through, '__defaults__', (f,))
    monkeypatch.setattr(cloud.M.dec_state, '__defaults__', (f,))
    monkeypatch.setattr(cloud, 'dec_summary', lambda: 'ok')
    monkeypatch.setattr(cloud, 'idle_repair', lambda st, report, budget_s=0: 0)   # 空档补漏单独测
    monkeypatch.setattr(cloud, 'IDLE_REPAIR_GAP', 0.0)
    return f, date


def test_dec_wait_skips_until_other_batches_done(monkeypatch, tmp_path):
    _dec_env(monkeypatch, tmp_path, {'through': '2026-12-10'})
    st = cloud.State(60)
    st.batches = {'B14-2016': [0, 9, '待续（本轮时间到）', 0.0], 'B15': [1, 1, '完成', 0.0]}
    monkeypatch.setattr(cloud, 'run_thetadl', lambda *a, **k: pytest.fail('别的批没完不该守'))
    cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st, tmp_path / 's', False, every=0.01)
    assert st.batches['B15'][2] == '完成'


def test_dec_wait_tops_up_new_day_then_waits_until_time_up(monkeypatch, tmp_path):
    import json
    f, date = _dec_env(monkeypatch, tmp_path, {'through': '2026-12-16'})
    st = cloud.State(60)
    st.batches = {'B14-2016': [9, 9, '完成', 0.0], 'B15': [1, 1, '完成', 0.0]}
    days = iter([date(2026, 12, 17)] * 2 + [date(2026, 12, 17)] * 3)
    def newest():
        try:
            return next(days)
        except StopIteration:
            st.stop.set()
            return date(2026, 12, 17)
    runs = []
    def run(name, args, skip, base, est, st, cmd=None):
        runs.append(cmd)
        f.write_text(json.dumps({'through': '2026-12-17'}), encoding='utf-8')
        return 0
    monkeypatch.setattr(cloud, 'run_thetadl', run)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st, tmp_path / 's', False, every=0.01, newest=newest)
    assert runs == [[sys.executable, '-B', str(cloud.DEC)]]
    assert st.complete is False and st.batches['B15'][2] == '待续（本轮时间到）'   # 不写 ALL_DONE，下一轮接着守


def test_dec_wait_runs_repair_in_idle_gaps_between_dec_checks(monkeypatch, tmp_path):
    """2026-12-19 用户要：没下载的时候不间断地重跑补漏。等 12 月下一天时每遍补漏完歇一会儿就再跑，
    补 12 月要下的时候先下 12 月（不和补漏同时占会话）；本机常驻（--local）不跑。"""
    import json
    f, date = _dec_env(monkeypatch, tmp_path, {'through': '2026-12-16'})
    st = cloud.State(3600)
    st.batches = {'B15': [1, 1, '完成', 0.0]}
    order = []
    days = iter([date(2026, 12, 16)] * 3 + [date(2026, 12, 17)] * 2)

    def newest():
        try:
            return next(days)
        except StopIteration:
            st.stop.set()
            return date(2026, 12, 17)

    def run(name, args, skip, base, est, st, cmd=None):
        order.append('dec')
        f.write_text(json.dumps({'through': '2026-12-17'}), encoding='utf-8')
        return 0
    monkeypatch.setattr(cloud, 'run_thetadl', run)
    monkeypatch.setattr(cloud, 'idle_repair', lambda st, report, budget_s=0: order.append(('repair', budget_s)) or 0)
    monkeypatch.setattr(cloud, 'IDLE_REPAIR_GAP', 0.0)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st, tmp_path / 's', False, every=0.01, newest=newest)
    assert [x if x == 'dec' else 'repair' for x in order] == ['repair', 'repair', 'repair', 'dec', 'repair']
    assert all(0 < x[1] <= cloud.IDLE_REPAIR_BUDGET for x in order if x != 'dec')
    order.clear()
    st2 = cloud.State(60)
    st2.batches = {'B15': [1, 1, '完成', 0.0]}
    f.write_text(json.dumps({'through': '2026-12-17'}), encoding='utf-8')
    n = {'w': 0}
    real = st2.stop.wait
    def wait(t):
        n['w'] += 1
        if n['w'] >= 2:
            st2.stop.set()
        return real(0)
    monkeypatch.setattr(st2.stop, 'wait', wait)
    cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st2, tmp_path / 's', False, every=0.01,
                   newest=lambda: date(2026, 12, 17), repair=False)
    assert order == []


def test_idle_repair_runs_repair_round_subprocess_and_stops_with_round(monkeypatch):
    import subprocess as sp
    seen = {}

    class P:
        def __init__(self, cmd, **k):
            seen['cmd'] = cmd
            self.stdout, self.rc = iter(['GAPS x\n', '<!-- theta-repair-status -->\n']), None
        def poll(self):
            return self.rc
        def wait(self):
            self.rc = 0
            return 0
        def terminate(self):
            seen['term'] = True
    monkeypatch.setattr(sp, 'Popen', P)
    st = cloud.State(60)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cloud.idle_repair(st, True, budget_s=300) == 0
    assert seen['cmd'][-3:] == ['--repair-round', '300', '--report'] and st.repairs == 1
    assert 'REPAIR GAPS x' in out.getvalue() and 'theta-repair-status' not in out.getvalue()


def test_dec_wait_finishes_when_ended(monkeypatch, tmp_path):
    _dec_env(monkeypatch, tmp_path, {'through': '2026-12-29', 'ended': {'at': '2026-12-30T05:00:00+00:00', 'detail': 'x'}})
    st = cloud.State(60)
    st.batches = {'B15': [1, 1, '完成', 0.0]}
    monkeypatch.setattr(cloud, 'run_thetadl', lambda *a, **k: pytest.fail('订阅停了不该再下'))
    cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st, tmp_path / 's', False, every=0.01)
    assert st.complete is True and st.batches['B15'][2] == '完成'


def test_dec_wait_failure_backs_off(monkeypatch, tmp_path):
    f, date = _dec_env(monkeypatch, tmp_path, {'through': '2026-12-10'})
    st = cloud.State(60)
    st.batches = {'B15': [1, 1, '完成', 0.0]}
    n = {'wait': 0}
    real = st.stop.wait
    def wait(t):
        n['wait'] += 1
        if n['wait'] >= 3:
            st.stop.set()
        return real(0)
    monkeypatch.setattr(st.stop, 'wait', wait)
    runs = []
    monkeypatch.setattr(cloud, 'run_thetadl', lambda *a, **k: runs.append(1) or 1)
    with contextlib.redirect_stdout(io.StringIO()):
        cloud.dec_wait([('B15', 'B15', [cloud.M.DEC_STEP])], st, tmp_path / 's', False, every=0.01,
                       clock=lambda: 1000.0, newest=lambda: date(2026, 12, 17))
    assert runs == [1] and st.batches['B15'][2] == '待续（本轮时间到）'
