"""repair 独立看门狗：纯判定、假 API 与工作流安全边界，均不访问网络。"""
from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / 'IB2/sellput/explore/theta_standard/repair_watch.py'
SPEC = importlib.util.spec_from_file_location('theta_repair_watch', PATH)
watch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(watch)
NOW = datetime(2026, 12, 10, 16, 0, tzinfo=UTC)


def stamp(seconds):
    return (NOW - timedelta(seconds=seconds)).isoformat()


def run(rid=1, status='in_progress'):
    return {'id': rid, 'status': status, 'created_at': stamp(9000), 'run_started_at': stamp(9000)}


def job(age=300, ended=None):
    steps = [{'name': '补缺（sweep）', 'status': 'in_progress', 'completed_at': None}]
    if ended is not None:
        steps = [{'name': '补缺（sweep）', 'status': 'completed', 'conclusion': 'cancelled', 'completed_at': stamp(ended)},
                 {'name': 'Complete job', 'status': 'completed', 'conclusion': 'success', 'completed_at': stamp(ended)}]
    return {'name': 'repair', 'status': 'in_progress', 'started_at': stamp(age), 'completed_at': None, 'steps': steps}


@pytest.mark.parametrize('status', ['queued', 'pending', 'waiting', 'requested', 'completed'])
def test_waiting_or_finished_is_never_force_cancelled(status):
    assert watch.force_reason(run(status=status), [job(age=9999, ended=999)], NOW) is None


def test_healthy_job_uses_real_job_start_not_run_creation():
    assert watch.force_reason(run(), [job(age=300)], NOW) is None


@pytest.mark.parametrize('ended,force', [(119, False), (120, True), (300, True)])
def test_reproduces_finished_steps_but_top_level_stuck(ended, force):
    assert bool(watch.force_reason(run(), [job(age=600, ended=ended)], NOW)) is force


def test_completed_job_with_stuck_run():
    j = {**job(), 'status': 'completed', 'completed_at': stamp(180)}
    assert watch.force_reason(run(), [j], NOW)


def test_incomplete_cleanup_is_not_a_terminal_job():
    j = job(ended=180)
    j['steps'].append({'name': 'Post checkout', 'status': 'in_progress', 'completed_at': None})
    assert watch.force_reason(run(), [j], NOW) is None


@pytest.mark.parametrize('age,force', [(1559, False), (1560, True), (1900, True)])
def test_absolute_execution_cap(age, force):
    assert bool(watch.force_reason(run(), [job(age=age)], NOW)) is force


def _stalled(name, started):
    """2026-12-11 实测：补缺步骤失败后下一步开了头就一直挂着（runner 已失联），job 与运行都不收尾。"""
    j = job(age=started + 60)
    j['steps'] = [{'name': '补缺（sweep）', 'status': 'completed', 'conclusion': 'failure', 'started_at': stamp(started + 60),
                   'completed_at': stamp(started)},
                  {'name': name, 'status': 'in_progress', 'conclusion': None, 'started_at': stamp(started), 'completed_at': None}]
    return j


@pytest.mark.parametrize('started,force', [(299, False), (300, True), (1200, True)])
def test_short_step_stalled_after_runner_loss(started, force):
    assert bool(watch.force_reason(run(), [_stalled('补完就收工', started)], NOW)) is force


@pytest.mark.parametrize('started,force', [(119, False), (120, True)])
def test_complete_job_stalled_after_runner_loss(started, force):
    assert bool(watch.force_reason(run(), [_stalled('Complete job', started)], NOW)) is force


def test_long_sweep_step_is_only_bounded_by_execution_cap():
    j = job(age=1500)
    j['steps'] = [{'name': '补缺（sweep）', 'status': 'in_progress', 'started_at': stamp(1490), 'completed_at': None}]
    assert watch.force_reason(run(), [j], NOW) is None


def _guard_calls(sequence):
    """sequence: 每次看守读到的 repair job（None 表示还没出现）。"""
    calls, it = [], iter(sequence)

    def call(method, path, body=None):
        calls.append((method, path))
        if method == 'POST':
            return None
        j = next(it)
        return {'jobs': ([] if j is None else [j]) + [{'name': 'guard', 'status': 'in_progress'}]}
    return calls, call


def test_self_guard_force_cancels_own_run_when_step_stalls():
    queued = {'name': 'repair', 'status': 'queued', 'steps': []}
    calls, call = _guard_calls([None, queued, _stalled('补完就收工', 299), _stalled('补完就收工', 300)])
    waits = []
    assert watch.guard_self('77', call=call, clock=lambda: NOW, wait=waits.append) == 0
    assert calls[-1] == ('POST', f'{watch.BASE}/runs/77/force-cancel')
    assert sum(m == 'POST' for m, _ in calls) == 1 and len(waits) == 3


def test_self_guard_exits_quietly_when_repair_finishes():
    done = job(age=60)
    done['status'] = 'completed'
    calls, call = _guard_calls([job(age=60), done])
    assert watch.guard_self('77', call=call, clock=lambda: NOW, wait=lambda s: None) == 0
    assert all(m == 'GET' for m, _ in calls)


def test_self_guard_never_cancels_while_waiting_for_session_lock():
    queued = {'name': 'repair', 'status': 'waiting', 'steps': [], 'started_at': stamp(3000)}
    calls, call = _guard_calls([queued] * 100000)
    assert watch.guard_self('77', call=call, clock=lambda: NOW, wait=lambda s: None, limit_s=0.05) == 0
    assert all(m == 'GET' for m, _ in calls)


def test_worker_has_in_run_guard_outside_session_lock():
    worker = (ROOT / '.github/workflows/theta-repair.yml').read_text(encoding='utf-8')
    head, jobs = worker.split('\njobs:\n', 1)
    assert 'thetadata-session' not in head                      # 锁只在 repair job 上
    repair, guard = jobs.split('\n  guard:\n', 1)
    assert 'group: thetadata-session' in repair and 'cancel-in-progress: false' in repair
    assert 'thetadata-session' not in guard and 'concurrency' not in guard
    assert '--self-run "$GITHUB_RUN_ID"' in guard and 'actions: write' in guard
    assert 'THETADATA_API_KEY' not in guard and 'HF_TOKEN' not in guard


def test_missing_jobs_or_timestamps_fail_closed():
    assert watch.force_reason(run(), [], NOW) is None
    assert watch.force_reason(run(), [{'name': 'repair', 'status': 'in_progress', 'steps': []}], NOW) is None


class Api:
    def __init__(self, runs=(), jobs=None, state='active', confirm_cancel=True):
        self.runs = list(runs)
        self.jobs = jobs or {}
        self.state = state
        self.confirm_cancel = confirm_cancel
        self.posts = []
        self.gets = []

    def __call__(self, method, path, body=None):
        if method == 'POST':
            self.posts.append((path, body))
            if path.endswith('/force-cancel') and self.confirm_cancel:
                rid = int(path.split('/')[-2])
                self.runs = [r for r in self.runs if r['id'] != rid]
            return None
        self.gets.append(path)
        url = urlsplit(path)
        if url.path.endswith('/theta-repair.yml'):
            return {'state': self.state}
        if url.path.endswith('/theta-repair.yml/runs'):
            status = parse_qs(url.query)['status'][0]
            return {'workflow_runs': [r for r in self.runs if r['status'] == status]}
        if url.path.endswith('/jobs'):
            rid = int(url.path.split('/')[-2])
            return {'jobs': self.jobs.get(rid, [])}
        raise AssertionError((method, path, body))


def test_force_cancel_releases_ghost_without_duplicate_successor():
    api = Api([run(), run(2, 'pending')], {1: [job(ended=180)]})
    assert watch.check(api, NOW) is False
    assert len(api.posts) == 1 and api.posts[0][0].endswith('/runs/1/force-cancel')


def test_force_cancel_without_successor_dispatches_after_confirmation():
    api = Api([run()], {1: [job(ended=180)]})
    watch.check(api, NOW)
    assert [p.rsplit('/', 1)[-1] for p, _ in api.posts] == ['force-cancel', 'dispatches']
    assert api.posts[-1][1] == {'ref': watch.REF, 'inputs': {'chain': '1'}}


def test_unconfirmed_force_cancel_does_not_dispatch_another_session():
    api = Api([run()], {1: [job(ended=180)]}, confirm_cancel=False)
    assert watch.check(api, NOW) is True
    assert len(api.posts) == 1 and api.posts[0][0].endswith('/force-cancel')


@pytest.mark.parametrize('state', ['disabled_manually', 'disabled_inactivity', 'deleted'])
def test_disabled_is_not_revived_or_cancelled(state):
    api = Api([run()], {1: [job(ended=180)]}, state=state)
    assert watch.check(api, NOW) is False
    assert not api.posts and len(api.gets) == 1


@pytest.mark.parametrize('status', ['pending', 'queued', 'waiting', 'requested'])
def test_existing_successor_is_not_duplicated(status):
    api = Api([run(2, status)])
    assert watch.check(api, NOW) is False
    assert not api.posts


def test_empty_chain_is_dispatched_once():
    api = Api()
    assert watch.check(api, NOW) is False
    assert len(api.posts) == 1 and api.posts[0][0].endswith('/dispatches')


def test_healthy_running_returns_follow_without_mutation():
    api = Api([run()], {1: [job()]})
    assert watch.check(api, NOW) is True
    assert not api.posts


def test_dry_run_never_mutates():
    api = Api([run()], {1: [job(ended=180)]})
    watch.check(api, NOW, dry_run=True)
    assert not api.posts
    api = Api()
    watch.check(api, NOW, dry_run=True)
    assert not api.posts


def test_api_error_is_not_treated_as_empty_queue():
    api = Api()
    def broken(method, path, body=None):
        if path.endswith('/theta-repair.yml'):
            return {'state': 'active'}
        raise RuntimeError('GitHub HTTP 503')
    with pytest.raises(RuntimeError, match='503'):
        watch.check(broken, NOW)
    assert not api.posts


def test_second_scan_prevents_dispatch_if_successor_arrived():
    api = Api()
    base = api.__call__
    seen = 0
    def raced(method, path, body=None):
        nonlocal seen
        if '/runs?' in path and 'status=in_progress' in path:
            seen += 1
            if seen == 2:
                api.runs = [run(2, 'pending')]
        return base(method, path, body)
    watch.check(raced, NOW)
    assert not api.posts


def test_disable_during_check_prevents_dispatch():
    api = Api()
    base = api.__call__
    seen = 0
    def disabled(method, path, body=None):
        nonlocal seen
        if method == 'GET' and path.endswith('/theta-repair.yml'):
            seen += 1
            if seen >= 2:
                api.state = 'disabled_manually'
        return base(method, path, body)
    watch.check(disabled, NOW)
    assert not api.posts


def test_pagination_is_not_truncated():
    def pages(method, path, body=None):
        page = int(parse_qs(urlsplit(path).query)['page'][0])
        return {'jobs': [{'id': x} for x in (range(100) if page == 1 else range(100, 101))]}
    assert len(watch.pages(pages, 'repos/x/y/jobs', 'jobs')) == 101


def test_workflow_keeps_watcher_outside_session_and_bounds_worker():
    worker = (ROOT / '.github/workflows/theta-repair.yml').read_text(encoding='utf-8')
    guard = (ROOT / '.github/workflows/theta-repair-watch.yml').read_text(encoding='utf-8')
    assert 'group: thetadata-session' in worker and 'cancel-in-progress: false' in worker
    assert 'timeout-minutes: 25' in worker and 'timeout --signal=TERM --kill-after=30s' in worker
    assert 'BUDGET + 180' in worker and 'trap ' in worker
    assert 'group: theta-repair-watch' in guard and 'thetadata-session' not in guard
    assert 'types: [in_progress, completed]' in guard and "*/5 * * * *" in guard
    assert 'ref: main' in guard
    assert 'THETADATA_API_KEY' not in guard and 'HF_TOKEN' not in guard
    assert 'CYCLE_S' not in worker and 'steps.cool' not in worker


@pytest.mark.parametrize('exit_code', [0, 124, 137])
def test_executes_workflow_command_and_cleans_secret(tmp_path, exit_code):
    import os
    import subprocess
    import textwrap

    worker = (ROOT / '.github/workflows/theta-repair.yml').read_text(encoding='utf-8')
    block = worker.split('      - name: 补缺（sweep）', 1)[1].split('      - name:', 1)[0]
    command = textwrap.dedent(block.split('        run: |\n', 1)[1])
    (tmp_path / 'IB2').mkdir()
    args_file = tmp_path / 'args.txt'
    fake = 'timeout() { printf "%s\\n" "$@" > "$ARG_LOG"; return "$FAKE_EXIT"; }\n'
    env = {**os.environ, 'GITHUB_WORKSPACE': tmp_path.as_posix(), 'THETADATA_API_KEY': 'TEST_ONLY',
           'BUDGET': '900', 'ARG_LOG': args_file.as_posix(), 'FAKE_EXIT': str(exit_code)}
    result = subprocess.run(['bash', '-e', '-c', fake + command], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == exit_code, result.stderr
    assert args_file.read_text().splitlines() == ['--signal=TERM', '--kill-after=30s', '1080s', 'python', '-B',
                                                 'sellput/explore/theta_standard/cloud.py', '--repair-round', '900', '--report']
    assert not (tmp_path / 'IB2/.env').exists()


def test_disable_before_force_cancel_stops_mutation():
    api = Api([run()], {1: [job(ended=180)]})
    base = api.__call__
    seen = 0
    def disabled(method, path, body=None):
        nonlocal seen
        if method == 'GET' and path.endswith('/theta-repair.yml'):
            seen += 1
            if seen == 2:
                api.state = 'disabled_manually'
        return base(method, path, body)
    assert watch.check(disabled, NOW) is False
    assert not api.posts


def test_force_api_failure_is_visible_and_never_dispatches():
    api = Api([run()], {1: [job(ended=180)]})
    def broken(method, path, body=None):
        if method == 'POST':
            raise RuntimeError('force-cancel HTTP 503')
        return api(method, path, body)
    with pytest.raises(RuntimeError, match='force-cancel HTTP 503'):
        watch.check(broken, NOW)
    assert not api.posts


def test_setup_only_does_not_prove_runner_finished():
    j = job(age=600)
    j['steps'] = [{'name': 'Set up job', 'status': 'completed', 'completed_at': stamp(300)}]
    assert watch.force_reason(run(), [j], NOW) is None


@pytest.mark.parametrize('status', ['in_progress', 'completed'])
def test_conflicting_cancellation_keeps_monitor_alive(status):
    import urllib.error
    api = Api([run()], {1: [job(ended=180)]}, confirm_cancel=False)
    def conflict(method, path, body=None):
        if method == 'POST' and path.endswith('/force-cancel'):
            raise urllib.error.HTTPError(path, 409, 'Conflict', {}, None)
        if method == 'GET' and path.endswith('/runs/1'):
            if status == 'completed':
                api.runs.clear()
            return {'status': status}
        return api(method, path, body)
    assert watch.check(conflict, NOW) is (status == 'in_progress')
    assert not any(p.endswith('/dispatches') for p, _ in api.posts) if status == 'in_progress' else True


@pytest.mark.parametrize('code,retry', [(409, False), (403, False), (429, True), (500, True), (502, True), (503, True), (504, True)])
def test_retryable_http_errors_are_classified(code, retry):
    import urllib.error
    assert watch.retryable(urllib.error.HTTPError('url', code, 'error', {}, None)) is retry


def test_transient_failure_does_not_end_monitor(monkeypatch):
    import urllib.error
    ticks = []
    def check(**kwargs):
        ticks.append(1)
        if len(ticks) == 1:
            raise urllib.error.URLError('temporary network failure')
        return False
    monkeypatch.delenv('GITHUB_RUN_ID', raising=False)
    monkeypatch.setattr(watch, 'check', check)
    monkeypatch.setattr(watch, 'enabled', lambda call: len(ticks) < 2)
    monkeypatch.setattr(watch.threading.Event, 'wait', lambda self, seconds: None)
    assert watch.main([]) == 0
    assert len(ticks) == 2


def test_pending_only_does_not_end_monitor(monkeypatch):
    ticks = []
    monkeypatch.delenv('GITHUB_RUN_ID', raising=False)
    monkeypatch.setattr(watch, 'check', lambda **kwargs: ticks.append(1) or False)
    monkeypatch.setattr(watch, 'enabled', lambda call: len(ticks) < 2)
    monkeypatch.setattr(watch.threading.Event, 'wait', lambda self, seconds: None)
    assert watch.main([]) == 0
    assert len(ticks) == 2


@pytest.mark.parametrize('other', [None, 'pending', 'queued', 'in_progress'])
def test_watch_prequeues_one_successor(other):
    posts = []
    def call(method, path, body=None):
        if method == 'POST':
            posts.append((path, body))
            return None
        if '/runs?' in path:
            status = parse_qs(urlsplit(path).query)['status'][0]
            rows = [{'id': 10, 'status': 'in_progress'}] if status == 'in_progress' else []
            if other == status:
                rows.append({'id': 11, 'status': other})
            return {'workflow_runs': rows}
        return {'state': 'active'}
    watch.ensure_watch_successor(call, '10')
    assert len(posts) == (1 if other is None else 0)
    if posts:
        assert posts == [(f'{watch.BASE}/workflows/theta-repair-watch.yml/dispatches', {'ref': 'main'})]


@pytest.mark.parametrize('disabled', ['theta-repair.yml', 'theta-repair-watch.yml'])
def test_disabled_workflow_stops_watch_relay(disabled):
    def call(method, path, body=None):
        assert method == 'GET'
        return {'state': 'disabled_manually' if path.endswith(disabled) else 'active'}
    watch.ensure_watch_successor(call, '10')


def test_once_failure_remains_visible(monkeypatch):
    import urllib.error
    monkeypatch.setattr(watch, 'check', lambda **kwargs: (_ for _ in ()).throw(urllib.error.URLError('network')))
    with pytest.raises(urllib.error.URLError):
        watch.main(['--once'])


def test_permanent_failure_remains_visible(monkeypatch):
    import urllib.error
    monkeypatch.delenv('GITHUB_RUN_ID', raising=False)
    monkeypatch.setattr(watch, 'check', lambda **kwargs: (_ for _ in ()).throw(urllib.error.HTTPError('url', 403, 'Forbidden', {}, None)))
    with pytest.raises(urllib.error.HTTPError):
        watch.main([])


@pytest.mark.parametrize('value,valid', [('1', True), ('120', True), ('1800', True), ('0', False), ('1801', False), ('-1', False), ('nan', False), ('1;exit', False)])
def test_watch_duration_boundary(value, valid):
    import argparse
    if valid:
        assert watch.watch_seconds(value) == int(value)
    else:
        with pytest.raises(argparse.ArgumentTypeError):
            watch.watch_seconds(value)


def test_timed_watch_naturally_hands_over(monkeypatch):
    calls = []
    clock = iter([0, 0, 2])
    monkeypatch.setenv('GITHUB_RUN_ID', '10')
    monkeypatch.setattr(watch.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(watch, 'ensure_watch_successor', lambda call, rid, pending: calls.append(('relay', rid)) or True)
    monkeypatch.setattr(watch, 'check', lambda **kwargs: calls.append(('check', None)) or True)
    monkeypatch.setattr(watch.threading.Event, 'wait', lambda self, seconds: None)
    assert watch.main(['--watch-seconds', '1']) == 0
    assert calls == [('relay', '10'), ('check', None), ('check', None)]


def test_workflow_duration_is_env_quoted_and_trusted():
    guard = (ROOT / '.github/workflows/theta-repair-watch.yml').read_text(encoding='utf-8')
    assert 'watch_seconds:' in guard
    assert 'WATCH_SECONDS: ${{ inputs.watch_seconds' in guard
    assert '--watch-seconds "$WATCH_SECONDS"' in guard



def test_uncertain_dispatch_is_reconciled_not_blindly_repeated():
    api = Api()
    pending = set()
    posts = []
    def lost_response(method, path, body=None):
        if method == 'POST':
            posts.append(path)
            raise TimeoutError('accepted but response lost')
        return api(method, path, body)
    with pytest.raises(TimeoutError):
        watch.check(lost_response, NOW, dispatch_pending=pending)
    watch.check(lost_response, NOW, dispatch_pending=pending)
    watch.check(lost_response, NOW, dispatch_pending=pending)
    assert len(posts) == 1
    api.runs = [run(2, 'pending')]
    watch.check(lost_response, NOW, dispatch_pending=pending)
    assert not pending


def test_uncertain_watch_dispatch_is_not_repeated():
    pending = set()
    posts = []
    def call(method, path, body=None):
        if method == 'POST':
            posts.append(path)
            raise TimeoutError('accepted but response lost')
        if '/runs?' in path:
            return {'workflow_runs': []}
        return {'state': 'active'}
    with pytest.raises(TimeoutError):
        watch.ensure_watch_successor(call, '10', pending)
    assert watch.ensure_watch_successor(call, '10', pending) is False
    assert len(posts) == 1


def test_missing_watch_successor_at_deadline_is_failure(monkeypatch, capsys):
    clock = iter([0, 2])
    monkeypatch.setenv('GITHUB_RUN_ID', '10')
    monkeypatch.setattr(watch.time, 'monotonic', lambda: next(clock))
    def failure(*args):
        raise TimeoutError('relay response lost')
    monkeypatch.setattr(watch, 'ensure_watch_successor', failure)
    assert watch.main(['--watch-seconds', '1']) == 1
    output = capsys.readouterr().out
    assert '未确认后继' in output
    assert '已预排后继' not in output
