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
