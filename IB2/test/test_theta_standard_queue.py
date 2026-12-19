"""Standard 下载机队列（sellput/explore/theta_standard/run.py）离线单测：thetadl.main、HF 同步与列远端全部换成假的。
uv run python -B -m pytest IB2/test/test_theta_standard_queue.py -q
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_standard_run', HERE / 'run.py')
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run
_spec.loader.exec_module(run)
M = run.M

TS = ['--tier', 'standard']
SMALL = [
    ('X0-1', 'X0', ['option-quote', 'QQQ:10', *TS, '--start', '2016-01-01', '--end', '2016-02-29']),
    ('X0-2', 'X0', ['option-eod', 'QQQ:120', *TS, '--start', '2016-01-01', '--end', '2016-02-29']),
    ('X1-1', 'X1', ['option-greeks1', 'SPY:10', *TS, '--start', '2016-03-01', '--end', '2016-03-31']),
]


def _no_net(*a, **k):
    raise AssertionError('单测里不许联网 / 调 hf / 调 gh')


@pytest.fixture
def q(tmp_path, monkeypatch):
    """队列指到临时目录；默认的假下载按 plan 出的块写小文件、返回 0。"""
    root = tmp_path / 'extra'
    root.mkdir()
    monkeypatch.setattr(run, 'ROOT', root)
    monkeypatch.setattr(run, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(run, 'LOG', tmp_path / 'progress.log')
    monkeypatch.setattr(run, 'PAUSE', 0)
    monkeypatch.setattr(M, 'BATCHES', SMALL)
    monkeypatch.setattr(M, 'TIERS', ['X0', 'X1'])
    monkeypatch.setattr(run, 'hf', _no_net)
    monkeypatch.setattr(run, 'comment', _no_net)

    class Q:
        calls: list[str] = []
        rc: dict[str, int] = {}
        remote: dict[str, int] = {}
        syncs = 0

    by_args = {tuple(run.argv(args)): name for name, _, args in SMALL}

    def fake_thetadl(argv):
        assert '--plan' not in argv and argv[-2:] == ['--cache', str(root)]
        name = by_args[tuple(argv)]
        Q.calls.append(name)
        if Q.rc.get(name, 0):
            return Q.rc[name]
        for j in run.plan(argv[:-2])[0]:
            j.path.parent.mkdir(parents=True, exist_ok=True)
            j.path.write_bytes(b'x' * 10)
        return 0

    def fake_sync(dry_run=False):
        Q.syncs += 1
        Q.remote.update({p.relative_to(root).as_posix(): p.stat().st_size for p in root.rglob('*') if p.is_file()})
        return ''

    monkeypatch.setattr(run, 'run_thetadl', fake_thetadl)
    monkeypatch.setattr(run, 'sync', fake_sync)
    monkeypatch.setattr(run, 'remote_sizes', lambda files: dict(Q.remote))
    Q.root, Q.calls, Q.rc, Q.remote = root, [], {}, {}
    return Q


def test_order_and_filters(q):
    assert run.main([]) == 0
    assert q.calls == ['X0-1', 'X0-2', 'X1-1']
    q.calls.clear()
    run.STATE.unlink()
    assert run.main(['--tier', 'X1']) == 0 and q.calls == ['X1-1']
    q.calls.clear()
    run.STATE.unlink()
    assert run.main(['--only', 'X0-2', 'X1-1']) == 0 and q.calls == ['X0-2', 'X1-1']
    with pytest.raises(SystemExit):
        run.main(['--only', 'NOPE'])


def test_failure_continues_and_logs(q):
    q.rc['X0-1'] = 1
    assert run.main([]) == 1
    # 失败批没写出新文件：重试 STALLS 轮后放弃，后面的批照常下
    assert q.calls == ['X0-1'] * run.STALLS + ['X0-2', 'X1-1']
    state = run.load_state()
    assert state['X0-1']['status'] == 'failed' and state['X0-1']['rc'] == 1
    assert state['X0-2']['status'] == 'downloaded' and state['X0-2']['files'] == 2
    log = run.LOG.read_text(encoding='utf-8').splitlines()
    assert len(log) == 3 and 'X0-1 下载 rc=1' in log[0] and 'X1-1 下载 rc=0' in log[2]


def test_resume_skips_done_batches(q):
    q.rc['X0-2'] = 1
    run.main([])
    q.calls.clear()
    q.rc.clear()
    assert run.main([]) == 0
    assert q.calls == ['X0-2']            # 只重跑失败的
    q.calls.clear()
    assert run.main([]) == 0 and q.calls == []


def test_sync_then_free_only_verified_intraday(q):
    assert run.main(['--sync', '--free']) == 0
    assert q.syncs == 3
    left = sorted(p.relative_to(q.root).as_posix() for p in q.root.rglob('*.parquet'))
    assert left and all(p.startswith('option_eod/') for p in left)   # 盘中文件删了，EOD 留着
    state = run.load_state()
    assert {s['status'] for s in state.values()} == {'freed'}
    assert state['X0-1']['freed'] == 2 and state['X0-2']['freed'] == 0
    # 再跑：已释放的批不再下载、不再同步
    q.calls.clear()
    assert run.main(['--sync', '--free']) == 0 and q.calls == [] and q.syncs == 3


def test_free_refuses_when_remote_mismatch(q, monkeypatch):
    def bad_remote(files):
        return {f: n + 1 if f.startswith('option_quote_') else n for f, n in q.remote.items()}
    monkeypatch.setattr(run, 'remote_sizes', bad_remote)
    assert run.main(['--sync', '--free', '--only', 'X0-1']) == 1
    st = run.load_state()['X0-1']
    assert st['status'] == 'sync_failed' and st['mismatch']
    assert len(list(q.root.rglob('*.parquet'))) == 2                 # 一个都没删
    assert 'X0-1 同步 失败' in run.LOG.read_text(encoding='utf-8')
    # 核对修好后重跑：不重新下载，直接同步、核对、释放
    monkeypatch.setattr(run, 'remote_sizes', lambda files: dict(q.remote))
    q.calls.clear()
    assert run.main(['--sync', '--free', '--only', 'X0-1']) == 0
    assert q.calls == [] and run.load_state()['X0-1']['status'] == 'freed'
    assert not list(q.root.rglob('*.parquet'))


def test_free_unit_checks_each_file(q):
    d = q.root / 'option_quote_1m' / 'underlying=QQQ'
    d.mkdir(parents=True)
    (d / 'a.parquet').write_bytes(b'xx')
    (d / 'a.nodata').write_bytes(b'')
    files = {'option_quote_1m/underlying=QQQ/a.parquet': 2, 'option_quote_1m/underlying=QQQ/a.nodata': 0}
    with pytest.raises(RuntimeError):
        run.free(files, {})                                         # 远端没有：不删
    assert (d / 'a.parquet').exists()
    assert run.free(files, {'option_quote_1m/underlying=QQQ/a.parquet': 2}) == ['option_quote_1m/underlying=QQQ/a.parquet']
    assert not (d / 'a.parquet').exists() and (d / 'a.nodata').exists()


def test_plan_is_offline(q, monkeypatch, capsys):
    monkeypatch.setattr(run, 'run_thetadl', _no_net)
    monkeypatch.setattr(run, 'sync', _no_net)
    monkeypatch.setattr(run, 'remote_sizes', _no_net)
    monkeypatch.setattr(run.T, 'make_client', _no_net)
    run.note(run.load_state(), 'X0-2', status='synced', files=2, bytes=20)
    assert run.main(['--plan']) == 0
    out = capsys.readouterr().out
    assert 'X0-1   X0 [未开]' in out and 'X0-2   X0 [已同步' in out and 'X1-1' in out
    assert '2 块，已缓存 0' in out and '共 3 批' in out
    assert not run.LOG.exists()


def test_free_requires_sync(q):
    with pytest.raises(SystemExit):
        run.main(['--free'])


def test_real_manifest():
    names = [n for n, _, _ in M.BATCHES]
    assert M.load_pool() is None, '本目录有 pool.json（云端拉回的 B11 名单），本测试按没有名单写'
    assert not M.REF_FILE.exists(), '本目录有 ref.json（云端拉回的 B13 汇总），本测试按没有汇总写'
    assert names[0] == 'B0-1' and len(names) == 164 and 'B3-11' not in names
    assert {t: sum(1 for _, x, _ in M.BATCHES if x == t) for t in M.TIERS} == \
        {'B0': 5, 'B1': 6, 'B3': 21, 'B4': 1, 'B6': 66, 'B7': 11, 'B8': 2, 'B9': 22, 'B10': 11, 'B11': 1, 'B12': 11, 'B13': 1, 'B15': 1, 'B16': 5}
    # B7（2026-12-08）：排在 B6 前，只下 2026-11；trade_quote 全 79 只不限到期日；G4 收到 16:15；EOD / OI 最后
    b7 = [n for n in names if n.startswith('B7-')]
    assert names.index(b7[-1]) < names.index('B6-QQQ-2026') and b7[0] == 'B7-1' and b7[-2:] == ['B7-4', 'B7-5']
    by7 = {n: a for n, _, a in M.BATCHES if n.startswith('B7-')}
    assert all(a[a.index('--start') + 1] == '2026-11-01' and a[a.index('--end') + 1] == '2026-11-30' for a in by7.values())
    assert len([s for s in by7['B7-1'] if s.endswith(':all')]) == 79 and 'SPXW:all' in by7['B7-1']
    assert {'TSM:45', 'QQQ:45', 'NDXP:45'} <= set(by7['B7-2']) and '0930-1615' in by7['B7-2']
    assert 'SOXL:10' in by7['B7-3'] and 'TSM:10' not in by7['B7-3'] and '--window' not in by7['B7-3']
    # B8：trade_quote 其余 54 只不限到期日，2016-01 → 2026-10；之后是 2026-12-13 加的 B9、B12
    assert names.index('B8-2') == names.index('B8-1') + 1 < names.index('B9-1-2026')
    b8 = {n: a for n, _, a in M.BATCHES if n.startswith('B8-')}
    assert {'SPXW:all', 'NDXP:all', 'SPX:all', 'XND:all'} <= set(b8['B8-1'])
    assert len([s for s in b8['B8-2'] if s.endswith(':all')]) == 44 and 'UVXY:all' in b8['B8-2'] and 'SMH:all' not in b8['B8-2']
    assert all(a[a.index('--end') + 1] == '2026-10-31' for a in b8.values())
    # B9（2026-12-13）：79 只 EOD、OI 全链（dte3650），2016-01 → 2026-11，按年、从新到旧；B12：其余 46 只 1 分钟 dte45，排最后
    by_name = {n: a for n, _, a in M.BATCHES}
    b9 = {n: a for n, _, a in M.BATCHES if n.startswith('B9-')}
    assert len(b9) == 22 and all(len([s for s in a if s.endswith(':3650')]) == 79 for a in b9.values())
    assert b9['B9-1-2026'][0] == 'option-eod' and b9['B9-2-2016'][0] == 'option-oi'
    assert b9['B9-1-2026'][b9['B9-1-2026'].index('--end') + 1] == '2026-11-30'
    # B10：79 只 Greeks EOD 全部到期日，按年从新到旧，排在 B9 后；B11 没名单时是一个排名单的占位批，排在 B12 前
    b10 = [(n, a) for n, _, a in M.BATCHES if n.startswith('B10-')]
    assert [n for n, _ in b10] == [f'B10-{y}' for y in range(2026, 2015, -1)]
    assert names.index('B9-2-2016') + 1 == names.index('B10-2026')
    assert all(a[0] == 'option-greeks-eod' and len([s for s in a if s.endswith(':3650')]) == 79 for _, a in b10)
    assert b10[0][1][b10[0][1].index('--end') + 1] == '2026-11-30'
    # 2026-12-19 起：B10 后先是 B15（补 12 月，每轮先落袋）、B16（SpaceX、Anthropic），再是 B11（扩大后的名单）
    i15 = names.index('B15')
    assert names[i15 - 1] == 'B10-2016' and by_name['B15'] == [M.DEC_STEP]
    b16 = {n: a for n, _, a in M.BATCHES if n.startswith('B16-')}
    assert names[i15 + 1:i15 + 6] == sorted(b16) and [a[0] for a in b16.values()] == \
        ['option-eod', 'option-oi', 'option-greeks-eod', 'option-quote', 'option-trade-quote']
    assert names[i15 + 6] == 'B11-0' and by_name['B11-0'] == [M.POOL_STEP]
    # B13（2026-12-15）：利率 2016 起、分红与拆股，一个占位批，排在 B11 EOD 后、B11 OI 前；没有名单时紧跟 B11-0
    assert names.index('B11-0') + 1 == names.index('B13') and by_name['B13'] == [M.REF_STEP]
    assert names.index('B13') + 1 == names.index('B12-2026')
    b12 = [(n, a) for n, _, a in M.BATCHES if n.startswith('B12-')]
    assert names[-11:] == [n for n, _ in b12] and b12[0][0] == 'B12-2026' and b12[-1][0] == 'B12-2016'
    assert {(j.sym, j.a.month) for j in run.plan(b16['B16-1'])[0]} == \
        {('ANT', 11), *(('SPCX', m) for m in range(6, 12))}
    a12 = b12[0][1]
    assert len([s for s in a12 if s.endswith(':45')]) == 46 and 'SOXL:45' in a12 and 'AAPL:45' not in a12 \
        and 'FB:45' not in a12 and '--window' not in a12
    b31 = {n: a for n, _, a in M.BATCHES}['B3-1-2019']
    assert 'SOXL:30' in b31 and 'AAPL:10' in b31 and 'QQQ:10' not in b31 and 'SPX:10' not in b31
    real = [a for _, _, a in M.BATCHES if not M.is_script(a)]
    assert all('--tier' in a and 'standard' in a for a in real)
    assert all('--end' in a for a in real)          # 都截到总目标的止期，不跟着日历多下
    by = {n: a for n, _, a in M.BATCHES}
    assert 'IWM:45' in by['B3-12'] and '0930-1615' in by['B3-12'] and 'TSM:45' in by['B3-13'] and 'FB:45' in by['B3-13']
    assert 'TSM:10' not in by['B3-8'] and 'IWM:45' in by['B1-6']
    assert {'QQQ:all', 'SPY:all', 'IWM:all', 'GLD:all', 'XLF:all', 'NVDA:all', 'TSM:all', 'FB:all', 'NDXP:10'} <= set(by['B4-2'])
    # B6：1 秒全段按年、从新到旧，QQQ 最先；QQQ 参数与已下的 2025-10 → 2026-10 相同；2026 截到 10-31；不下 tick
    b6 = [n for n in names if n.startswith('B6-')]
    assert b6[0] == 'B6-QQQ-2026' and b6[10] == 'B6-QQQ-2016' and b6[11] == 'B6-SPXW-2026' and b6[-1] == 'B6-NDXP-2016'
    q = by['B6-QQQ-2026']
    assert q[q.index('--band') + 1] == '5' and q[q.index('--nexp') + 1] == '3' and q[q.index('--end') + 1] == '2026-10-31'
    assert 'FB:10' in by['B6-A-2019'] and 'META:10' in by['B6-A-2019'] and 'IWM:10' in by['B6-A-2019']
    assert not any('tick' in a for _, _, a in M.BATCHES)


def test_real_manifest_parses_in_thetadl(tmp_path, monkeypatch):
    """每批的参数都能过 thetadl 的解析（只 --plan，指到空临时目录）。"""
    KNOWN_BAD = {'B11-0', 'B13', 'B15'}      # B11 排名单、B13 参考数据、B15 补 12 月的占位批不是 thetadl 调用，只有云端队列跑它
    monkeypatch.setattr(run, 'ROOT', tmp_path)
    bad = {n for n, _, a in M.BATCHES if run.plan(a)[2]}
    assert bad == KNOWN_BAD


def test_b11_expands_from_pool(tmp_path, monkeypatch):
    """有名单时 B11 = EOD、OI 各按年一批（dte120，去掉 79 只），参数都过得了 thetadl 解析；没有名单时 run.plan 报参数错误。"""
    f = tmp_path / 'pool.json'
    f.write_text(json.dumps({'version': 2, 'pool': ['XSP', 'AAPL', 'RIVN', 'BRKB']}), encoding='utf-8')
    rows = M.b11(M.load_pool(f))
    assert [n for n, _, _ in rows] == [*[f'B11-1-{y}' for y in range(2026, 2015, -1)],
                                       *[f'B11-2-{y}' for y in range(2026, 2015, -1)]]
    assert rows[0][2][:4] == ['option-eod', 'XSP:120', 'RIVN:120', 'BRKB:120'] and rows[11][2][0] == 'option-oi'
    monkeypatch.setattr(run, 'ROOT', tmp_path)
    assert not any(run.plan(a)[2] for _, _, a in rows)
    assert M.load_pool(tmp_path / 'none.json') is None and M.b11(None) == [('B11-0', 'B11', [M.POOL_STEP])]
    assert run.plan([M.POOL_STEP])[2]


def test_download_not_blocked_by_slow_sync(q, monkeypatch):
    """同步卡住时下载照常往下走：第一个同步放行前，三批都已下完。"""
    import threading
    all_down, seen = threading.Event(), []
    real = run.run_thetadl

    def thetadl(argv):
        rc = real(argv)
        if len(q.calls) == len(SMALL):
            all_down.set()
        return rc

    def slow_sync(dry_run=False):
        assert all_down.wait(5), '下载被同步卡住了'
        seen.append(len(q.calls))
        q.remote.update({p.relative_to(q.root).as_posix(): p.stat().st_size for p in q.root.rglob('*') if p.is_file()})
        return ''

    monkeypatch.setattr(run, 'run_thetadl', thetadl)
    monkeypatch.setattr(run, 'sync', slow_sync)
    monkeypatch.setattr(run, 'free_gb', lambda: 1e6)
    assert run.main(['--sync']) == 0
    assert seen[0] == len(SMALL) and len(seen) == len(SMALL)
    assert {s['status'] for s in run.load_state().values()} == {'synced'}


def test_low_disk_waits_for_sync(q, monkeypatch):
    """磁盘低于 MIN_FREE_GB：下一批开下前先等已排队的同步做完。"""
    order = []
    real_dl, real_sync = run.run_thetadl, run.sync
    monkeypatch.setattr(run, 'run_thetadl', lambda argv: order.append('dl') or real_dl(argv))
    monkeypatch.setattr(run, 'sync', lambda dry_run=False: order.append('sync') or real_sync(dry_run))
    monkeypatch.setattr(run, 'free_gb', lambda: 1.0)
    assert run.main(['--sync']) == 0
    assert order == ['dl', 'sync', 'dl', 'sync', 'dl', 'sync']


def test_select_skips_paused_unless_named(monkeypatch):
    """暂停的批默认不进队列；--only 点名时照样能跑；档过滤也不放出暂停的批。现行 PAUSED 为空，用替身名单测机制。"""
    import run as R
    M = R.M
    assert R.select(None, None) == M.BATCHES                    # 2026-12-03 起暂停名单清空
    monkeypatch.setattr(M, 'PAUSED', {'B6-QQQ-2026', 'B4-2'})
    names = [n for n, _, _ in R.select(None, None)]
    assert not set(names) & M.PAUSED and len(names) == len(M.BATCHES) - 2
    assert [n for n, _, _ in R.select(None, ['B6-QQQ-2026'])] == ['B6-QQQ-2026']
    assert [n for n, _, _ in R.select(['B4'], None)] == []


def test_b13_sits_between_b11_eod_and_oi(tmp_path, monkeypatch):
    """有名单时 B13 排在 B11-1-2016 后、B11-2-2026 前；ref.json 已有就不再排。"""
    f = tmp_path / 'pool.json'
    f.write_text(json.dumps({'version': 2, 'pool': ['XSP', 'RIVN']}), encoding='utf-8')
    monkeypatch.setattr(M, 'POOL_FILE', f, raising=False)
    rows = M.b11(M.load_pool(f))
    eod = [r for r in rows if not r[0].startswith('B11-2-')]
    oi = [r for r in rows if r[0].startswith('B11-2-')]
    names = [n for n, _, _ in [*eod, *M.b13(tmp_path / 'ref.json'), *oi]]
    assert names[names.index('B11-1-2016') + 1] == 'B13' and names[names.index('B13') + 1] == 'B11-2-2026'
    (tmp_path / 'ref.json').write_text('{}', encoding='utf-8')
    assert M.b13(tmp_path / 'ref.json') == []
    assert M.is_script([M.REF_STEP]) and M.is_script([M.POOL_STEP]) and not M.is_script(['option-eod'])
    assert run.plan([M.REF_STEP])[2]


def test_b14_dec_specs_with_pool(tmp_path, monkeypatch):
    """有名单时：12 月规格加新增标的的 EOD、OI、Greeks EOD；B14 = 新增标的 Greeks EOD dte120 按年从新到旧；都过得了 thetadl 解析。"""
    f = tmp_path / 'pool.json'
    f.write_text(json.dumps({'version': 2, 'pool': ['XSP', 'AAPL', 'RIVN']}), encoding='utf-8')
    monkeypatch.setattr(M.pool_v1, '__defaults__', (f,))
    pool = M.load_pool(f)
    b14, specs = M.b14(pool), M.dec_specs(pool)
    assert [n for n, _, _ in b14] == [f'B14-{y}' for y in range(2026, 2015, -1)]
    assert b14[0][2][:3] == ['option-greeks-eod', 'XSP:120', 'RIVN:120'] and b14[0][2][-1] == '2026-11-30'
    assert [n for n, _ in specs][-3:] == ['pool-eod', 'pool-oi', 'pool-greeks-eod'] and len(specs) == 20
    assert len(M.dec_specs(None)) == 17 and len({n for n, _ in specs}) == 20 and M.b14(None) == []
    assert all(a[a.index('--start') + 1] == '2026-12-01' and a[a.index('--end') + 1] == '2026-12-31' for _, a in specs)
    monkeypatch.setattr(run, 'ROOT', tmp_path)
    assert not any(run.plan(a)[2] for _, _, a in b14) and not any(run.plan(a)[2] for _, a in specs)
    assert run.plan(b14[1][2])[0] and not run.plan(specs[0][1])[0]     # 2025 有块；12 月没走完，整月一块都不排


def test_pool_v1_is_rebuilt_and_dec_splits_new_names(tmp_path, monkeypatch):
    """2026-12-19 扩大名单：旧版（没有 version，前 300）当作没有 → B11 先重排；新版记着 v1，12 月补里 v1 沿用 pool-*（进度接着记），
    新加的另起 pool2-* 从 12-01 补。"""
    f = tmp_path / 'pool.json'
    f.write_text(json.dumps({'pool': ['XSP', 'RIVN'], 'top': 300}), encoding='utf-8')
    assert M.load_pool(f) is None and M.b11(M.load_pool(f)) == [('B11-0', 'B11', [M.POOL_STEP])] and M.b14(M.load_pool(f)) == []
    f.write_text(json.dumps({'version': 2, 'pool': ['XSP', 'RIVN', 'CRCL', 'MCK'], 'v1': ['XSP', 'RIVN']}), encoding='utf-8')
    monkeypatch.setattr(M.pool_v1, '__defaults__', (f,))
    # 12-19 用户定：只补 v1 之外的 13 只（POOL_EXTRA），v2 其余新增（CRCL）不下、不进 12 月补
    pool = M.load_pool(f)
    assert pool[:2] == ['XSP', 'RIVN'] and pool[2:] == M.POOL_EXTRA and 'CRCL' not in pool and len(pool) == 15
    specs = dict(M.dec_specs(pool))
    assert specs['pool-eod'][1:3] == ['XSP:120', 'RIVN:120'] and specs['long13-eod'][1:3] == ['MCK:120', 'FTNT:120']
    assert {'long13-oi', 'long13-greeks-eod'} <= set(specs) and not any(n.startswith('pool2') for n in specs)
    b11 = M.b11(pool)
    assert len(b11) == 22 and 'CRCL:120' not in b11[0][2] and 'SO:120' in b11[0][2]


def test_b15_until_dec_31(tmp_path):
    f = tmp_path / 'dec.json'
    assert M.b15(f) == [('B15', 'B15', [M.DEC_STEP])]
    f.write_text(json.dumps({'through': '2026-12-29'}), encoding='utf-8')
    assert M.b15(f) == [('B15', 'B15', [M.DEC_STEP])]
    f.write_text(json.dumps({'through': '2026-12-31'}), encoding='utf-8')
    assert M.b15(f) == [] and M.is_script([M.DEC_STEP]) and run.plan([M.DEC_STEP])[2]
