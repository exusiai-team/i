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
            retryable = not isinstance(exc, urllib.error.HTTPError) or exc.code in (429, 500, 502, 503, 504)
            if method != 'GET' or not retryable or attempt == 2:
                raise
            print(f'WARN GET retry {attempt + 1}: {type(exc).__name__}', flush=True)
            threading.Event().wait(2 ** attempt)
    raise AssertionError('unreachable')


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
        start = job.get('started_at')
        if start and (now - ts(start)).total_seconds() >= MAX_RUN_S:
            return '实际 job 运行超过 26 分钟硬上限'
    return None


def enabled(call) -> bool:
    return call('GET', f'{BASE}/workflows/{WORKFLOW}')['state'] == 'active'


def check(call=api, now: datetime | None = None, dry_run: bool = False) -> bool:
    """一轮巡检；返回是否仍有运行中的轮需要继续监视。接受取消不等于已释放锁。"""
    now = now or datetime.now(UTC)
    if not enabled(call):
        print('STOP theta-repair 已停用，不取消、不补派', flush=True)
        return False
    runs = active_runs(call)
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
            # 判定和动作之间可能已正常结束；只有明确证实 completed 才忽略 409。
            if exc.code != 409 or call('GET', f"{BASE}/runs/{run['id']}")['status'] != 'completed':
                raise
        changed = True
    if changed or not runs:
        # 不从“计划取消”的集合扣掉旧轮，重新读取实际状态；仍挂着就不另开会话。
        runs = active_runs(call)
        if not runs and enabled(call):
            print('DISPATCH 接力链为空，补派一轮' + ('（dry-run）' if dry_run else ''), flush=True)
            if not dry_run:
                call('POST', f'{BASE}/workflows/{WORKFLOW}/dispatches', {'ref': REF, 'inputs': {'chain': '1'}})
    return any(r['status'] == 'in_progress' for r in runs)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--once', action='store_true', help='只巡检一次')
    parser.add_argument('--dry-run', action='store_true', help='只打印，不取消、不补派；只巡检一次')
    args = parser.parse_args(argv)
    deadline = time.monotonic() + WATCH_S
    while True:
        follow = check(dry_run=args.dry_run)
        if args.once or args.dry_run or not follow:
            return 0
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print('巡检满 30 分钟退出，后续 workflow_run / cron 巡检接力', flush=True)
            return 0
        threading.Event().wait(min(INTERVAL_S, remaining))


if __name__ == '__main__':
    raise SystemExit(main())
