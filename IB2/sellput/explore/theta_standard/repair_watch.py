"""theta-repair 独立看门狗：终态挂起 / 超时强制收尾，链空才补派，不连行情源。

python repair_watch.py [--once] [--dry-run]
主入口在可信 main 的 theta-repair-watch.yml；不进入下载的 concurrency 组。
判定不依赖 issue 评论，避免 PATCH 503 被误判成下载卡死。
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

REPO = os.environ.get('GITHUB_REPOSITORY') or 'exusiai-team/i'
WORKFLOW = 'theta-repair.yml'
REF = 'i10/r1-thetadatadx'
ACTIVE = ('in_progress', 'pending', 'queued', 'waiting', 'requested')
TERMINAL_GRACE_S = 120
MAX_RUN_S = 26 * 60
SWEEP_STEP = '补缺（sweep）'    # 只有它会合法地跑很久（预算 + 180s），由 MAX_RUN_S 兜底
STEP_STALL_S = 5 * 60          # 其余步骤都是几秒的事：开始后 5 分钟还没结束，就是 runner 已失联（2026-12-11 实测）
INTERVAL_S = 30
WATCH_S = 30 * 60
BASE = f'repos/{REPO}/actions'


def api(method: str, path: str, body: dict | None = None):
    """只重试幂等 GET；POST 超时不能当作没执行，更不能盲目重派。"""
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if not token:
        raise RuntimeError('需要 GH_TOKEN / GITHUB_TOKEN（Actions write）')
    req = urllib.request.Request(
        f'https://api.github.com/{path}', method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json',
                 'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'theta-repair-watch'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
            return json.loads(raw) if raw else None
        except (urllib.error.URLError, TimeoutError) as exc:
            if method != 'GET' or not retryable(exc) or attempt == 2:
                raise
            print(f'WARN GET retry {attempt + 1}: {type(exc).__name__}', flush=True)
            threading.Event().wait(2 ** attempt)
    raise AssertionError('unreachable')


def retryable(exc) -> bool:
    return not isinstance(exc, urllib.error.HTTPError) or exc.code in (429, 500, 502, 503, 504)


def ensure_watch_successor(call, current_id: str, dispatch_pending: set | None = None) -> bool:
    """预排独立巡检后继；只在两个工作流均启用且无后继时派 main。"""
    dispatch_pending = dispatch_pending if dispatch_pending is not None else set()
    workflow = f'{BASE}/workflows/theta-repair-watch.yml'
    if not enabled(call) or call('GET', workflow)['state'] != 'active':
        return False
    for status in ACTIVE:
        runs = pages(call, f'{workflow}/runs?status={status}', 'workflow_runs')
        if any(str(run['id']) != current_id and run['status'] in ACTIVE for run in runs):
            dispatch_pending.discard('watch')
            return True
    if 'watch' in dispatch_pending:
        print('WARN 巡检派单结果未确认；仅对账，不重复派单', flush=True)
        return False
    if enabled(call) and call('GET', workflow)['state'] == 'active':
        dispatch_pending.add('watch')
        call('POST', f'{workflow}/dispatches', {'ref': 'main'})
        print('WATCH_RELAY 已提交 main 后继巡检；下一轮核对可见性', flush=True)
    return False


def pages(call, path: str, key: str) -> list[dict]:
    out, page = [], 1
    while True:
        join = '&' if '?' in path else '?'
        batch = call('GET', f'{path}{join}per_page=100&page={page}')[key]
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


def active_runs(call) -> list[dict]:
    # 按状态取，不让最新 100 条完成记录把老幽灵运行挤掉。
    found = {}
    for status in ACTIVE:
        for run in pages(call, f'{BASE}/workflows/{WORKFLOW}/runs?status={status}', 'workflow_runs'):
            if run['status'] in ACTIVE:
                found[run['id']] = run
    return list(found.values())


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def force_reason(run: dict, jobs: list[dict], now: datetime) -> str | None:
    """只对真正运行的 repair 判定；排队与缺失时间戳一律不按超时处理。"""
    if run['status'] != 'in_progress':
        return None
    for job in jobs:
        if job.get('name') != 'repair' or job.get('status') not in ('in_progress', 'completed'):
            continue
        steps = job.get('steps', [])
        terminal = job.get('status') == 'completed' or (
            any(s.get('name') == 'Complete job' and s.get('status') == 'completed' for s in steps)
            and all(s.get('status') == 'completed' for s in steps))
        ended = [s['completed_at'] for s in steps if s.get('completed_at')]
        if job.get('completed_at'):
            ended.append(job['completed_at'])
        if terminal and ended and (now - max(map(ts, ended))).total_seconds() >= TERMINAL_GRACE_S:
            return '所有步骤/job 已结束超过 120 秒，但运行仍占锁'
        # runner 被饿死 / 失联时 GitHub 不会自己收尾：补缺步骤失败后「补完就收工」或「Complete job」开了头就一直挂着，
        # 以前要等到 26 分钟硬上限（再加 force-cancel 生效的几分钟），接力链每轮白等约半小时
        for st in steps:
            if st.get('status') == 'completed' or not st.get('started_at') or st.get('name') == SWEEP_STEP:
                continue
            limit = TERMINAL_GRACE_S if st.get('name') == 'Complete job' else STEP_STALL_S
            if (now - ts(st['started_at'])).total_seconds() >= limit:
                return f"步骤「{st.get('name')}」开始后 {limit // 60} 分钟仍没结束，runner 多半已失联"
        start = job.get('started_at')
        if start and (now - ts(start)).total_seconds() >= MAX_RUN_S:
            return '实际 job 运行超过 26 分钟硬上限'
    return None


def enabled(call) -> bool:
    return call('GET', f'{BASE}/workflows/{WORKFLOW}')['state'] == 'active'


def check(call=api, now: datetime | None = None, dry_run: bool = False, dispatch_pending: set | None = None) -> bool:
    """一轮巡检；返回是否仍有运行中的轮需要继续监视。接受取消不等于已释放锁。"""
    dispatch_pending = dispatch_pending if dispatch_pending is not None else set()
    now = now or datetime.now(UTC)
    if not enabled(call):
        print('STOP theta-repair 已停用，不取消、不补派', flush=True)
        return False
    runs = active_runs(call)
    if runs:
        dispatch_pending.discard('repair')
    seen = ', '.join(f"{r['id']}:{r['status']}" for r in runs) or '空'
    print(f'[{now:%Y-%m-%d %H:%M:%S}Z] theta-repair {seen}', flush=True)
    changed = False
    for run in runs:
        if run['status'] != 'in_progress':
            continue
        jobs = pages(call, f"{BASE}/runs/{run['id']}/jobs?filter=latest", 'jobs')
        reason = force_reason(run, jobs, now)
        if not reason:
            continue
        print(f"FORCE_CANCEL {run['id']}: {reason}" + ('（dry-run）' if dry_run else ''), flush=True)
        if dry_run:
            continue
        if not enabled(call):
            print('STOP 操作前发现已停用', flush=True)
            return False
        try:
            call('POST', f"{BASE}/runs/{run['id']}/force-cancel")
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise
            status = call('GET', f"{BASE}/runs/{run['id']}")['status']
            print(f"WARN force-cancel {run['id']} HTTP 409，当前 {status}；重查队列继续巡检", flush=True)
        changed = True
    if changed or not runs:
        # 不从“计划取消”的集合扣掉旧轮，重新读取实际状态；仍挂着就不另开会话。
        runs = active_runs(call)
        if not runs and enabled(call):
            print('DISPATCH 接力链为空，补派一轮' + ('（dry-run）' if dry_run else ''), flush=True)
            if not dry_run:
                if 'repair' in dispatch_pending:
                    print('WARN 补漏派单结果未确认；仅对账，不重复派单', flush=True)
                else:
                    dispatch_pending.add('repair')
                    call('POST', f'{BASE}/workflows/{WORKFLOW}/dispatches', {'ref': REF, 'inputs': {'chain': '1'}})
    return any(r['status'] == 'in_progress' for r in runs)


SELF_LIMIT_S = 58 * 60       # 同一轮里的看守最多守这么久：前一轮最多占锁约 26 分钟（排队）+ 本轮 repair job 26 分钟上限


def guard_self(run_id: str, call=api, clock=None, wait=None, limit_s: float = SELF_LIMIT_S) -> int:
    """同一轮 theta-repair 里的看守 job（不进 thetadata-session 组，与 repair job 同时开跑，跑在另一台 runner 上）：
    每 INTERVAL_S 秒看一次本轮的 repair job，用 force_reason 同样的判定；runner 失联、步骤挂住时直接 force-cancel 本轮，
    锁立刻释放、排着的下一轮马上接上。这样不靠 main 上的 theta-repair-watch 也能在几分钟内恢复。
    repair job 结束（成功 / 失败 / 跳过）就退出；只取消自己这一轮，从不派单。"""
    clock = clock or (lambda: datetime.now(UTC))
    wait = wait or (lambda s: threading.Event().wait(s))
    start = time.monotonic()
    while time.monotonic() - start < limit_s:
        try:
            jobs = [j for j in pages(call, f'{BASE}/runs/{run_id}/jobs?filter=latest', 'jobs') if j.get('name') == 'repair']
            if not jobs:
                print('SELF 还没看到 repair job，继续等', flush=True)
            elif all(j.get('status') == 'completed' for j in jobs):
                print(f"SELF repair job 已结束（{jobs[0].get('conclusion')}），看守退出", flush=True)
                return 0
            else:
                reason = force_reason({'status': 'in_progress'}, jobs, clock())
                if reason:
                    print(f'SELF_FORCE_CANCEL {run_id}: {reason}', flush=True)
                    try:
                        call('POST', f'{BASE}/runs/{run_id}/force-cancel')
                    except urllib.error.HTTPError as exc:
                        if exc.code != 409:
                            raise
                        print(f'WARN force-cancel {run_id} HTTP 409（多半已在取消）；看守退出', flush=True)
                    return 0
        except (urllib.error.URLError, TimeoutError) as exc:
            if not retryable(exc):
                raise
            print(f'WARN 看守 API 暂时失败：{exc}；下一次再看', flush=True)
        wait(INTERVAL_S)
    print('SELF 看守到时退出；repair job 自己的 25 分钟上限与 main 上的看门狗仍兜底', flush=True)
    return 0


def watch_seconds(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('巡检时长必须是 1–1800 秒整数') from exc
    if not 1 <= seconds <= WATCH_S:
        raise argparse.ArgumentTypeError('巡检时长必须在 1–1800 秒内')
    return seconds


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--once', action='store_true', help='只巡检一次')
    parser.add_argument('--dry-run', action='store_true', help='只打印，不取消、不补派；只巡检一次')
    parser.add_argument('--watch-seconds', type=watch_seconds, default=WATCH_S, help='巡检 1–1800 秒，后继用默认 1800 秒')
    parser.add_argument('--self-run', metavar='RUN_ID', help='只看守这一轮自己的 repair job（theta-repair.yml 的 guard job 用）')
    args = parser.parse_args(argv)
    if args.self_run:
        return guard_self(args.self_run)
    deadline = time.monotonic() + args.watch_seconds
    relay_ready = False
    dispatch_pending = set()
    current_id = os.environ.get('GITHUB_RUN_ID')
    while True:
        try:
            if not (args.once or args.dry_run or relay_ready):
                relay_ready = ensure_watch_successor(api, current_id, dispatch_pending) if current_id else True
            follow = check(dry_run=args.dry_run, dispatch_pending=dispatch_pending)
            if args.once or args.dry_run or (not follow and not enabled(api)):
                return 0
        except (urllib.error.URLError, TimeoutError) as exc:
            if args.once or args.dry_run or not retryable(exc):
                raise
            print(f'WARN 巡检 API 暂时失败：{exc}；下一轮重查，不假定队列为空', flush=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if current_id and not relay_ready:
                print('ERROR 巡检到期但未确认后继，需恢复控制面；不报告交接成功', flush=True)
                return 1
            print(f'巡检满 {args.watch_seconds} 秒退出，已确认后继；workflow_run / cron 仍兜底', flush=True)
            return 0
        threading.Event().wait(min(INTERVAL_S, remaining))


if __name__ == '__main__':
    raise SystemExit(main())
