"""theta-queue 看门狗（issue #10）：队列断了就续上，卡死了就掐掉。只用标准库，不连 ThetaData（不占会话）。
python watch.py [--stale] [--dry-run]

两处调用，逻辑相同：
- Actions：theta-queue-watch.yml，每当一轮 theta-queue 结束（成功 / 失败 / runner 失联 / 取消）由 workflow_run 触发；
  不靠 cron（这个仓库的 schedule 2026-12-01 全天没触发过）。
- 下载机 DESKTOP-4KEIUAR：计划任务 ThetaWatch 每 15 分钟跑一次，带 --stale（见 watch_task.cmd）。

规则：
1. workflow 停用（手动停 / 全部完成后自己 disable）→ 什么都不做。
2. --stale：在跑的那轮已经跑了 > START_GRACE 分钟、状态评论（<!-- theta-cloud-status -->）> STALE_MIN 分钟没更新 → 取消它
   （runner 饿死时状态评论先停：2026-12-02 run 46689643733 死前 45 分钟就不动了）。排着的下一轮会接上。
3. 没有在跑也没有排着的 → 派一轮（ref main）。
删不掉的幽灵 run（GHOST）不算排着。令牌：GH_TOKEN / GITHUB_TOKEN，其次 TOKEN_FILE，最后 `gh auth token`。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ.get('GITHUB_REPOSITORY') or 'exusiai-team/i'
WORKFLOW = 'theta-queue.yml'
ISSUE = 10
MARK = '<!-- theta-cloud-status -->'
GHOST = {46580995502}               # 2026-12-01 起一直 queued、GitHub 拒绝取消 / 删除的 run
ACTIVE = {'queued', 'in_progress', 'pending', 'waiting', 'requested'}
START_GRACE = 25                    # 分钟：开跑后拉回分片、列远端要几分钟才开始刷状态评论
STALE_MIN = 20                      # 分钟：状态评论每 60 秒更新一次，这么久不动就是卡死
TOKEN_FILE = Path.home() / '.config' / 'theta_watch_token'


def token() -> str:
    t = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if t:
        return t.strip()
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text(encoding='utf-8').strip()
    return subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True, check=True).stdout.strip()


def api(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(f'https://api.github.com/{path}', method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Authorization': f'Bearer {token()}', 'Accept': 'application/vnd.github+json',
                                          'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'theta-watch'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return json.loads(data) if data else None


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def active_runs() -> list[dict]:
    runs = api('GET', f'repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=30')['workflow_runs']
    return [r for r in runs if r['status'] in ACTIVE and r['id'] not in GHOST]


def status_updated() -> datetime | None:
    for c in api('GET', f'repos/{REPO}/issues/{ISSUE}/comments?per_page=100'):
        if c['body'].startswith(MARK):
            return ts(c['updated_at'])
    return None


def decide(state: str, runs: list[dict], updated: datetime | None, now: datetime, stale: bool) -> tuple[list[int], bool]:
    """纯函数：返回（要取消的 run id，是否派一轮）。"""
    if state != 'active':
        return [], False
    cancel = []
    if stale and updated is not None and (now - updated).total_seconds() > STALE_MIN * 60:
        cancel = [r['id'] for r in runs if r['status'] == 'in_progress'
                  and (now - ts(r.get('run_started_at') or r['created_at'])).total_seconds() > START_GRACE * 60]
    left = [r for r in runs if r['id'] not in cancel]
    return cancel, not left


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--stale', action='store_true', help='也检查在跑的那轮是否卡死（状态评论长时间不更新）')
    ap.add_argument('--dry-run', action='store_true', help='只打印决定，不取消、不派')
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    state = api('GET', f'repos/{REPO}/actions/workflows/{WORKFLOW}')['state']
    runs = active_runs() if state == 'active' else []
    updated = status_updated() if a.stale and runs else None
    cancel, dispatch = decide(state, runs, updated, now, a.stale)
    seen = ', '.join(f"{r['id']}:{r['status']}" for r in runs) or '无'
    age = f'{(now - updated).total_seconds() / 60:.0f} 分钟前' if updated else '—'
    print(f'[{now:%Y-%m-%d %H:%M}Z] workflow {state} · 在跑/排着 {seen} · 状态评论 {age} · '
          f'取消 {cancel or "无"} · {"派一轮" if dispatch else "不派"}{"（dry-run）" if a.dry_run else ""}', flush=True)
    if a.dry_run:
        return 0
    for rid in cancel:
        try:
            api('POST', f'repos/{REPO}/actions/runs/{rid}/cancel')
        except urllib.error.HTTPError as e:
            print(f'WARN 取消 {rid} 失败：{e.code}', flush=True)
    if dispatch:
        api('POST', f'repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches', {'ref': 'main'})
    return 0


if __name__ == '__main__':
    sys.exit(main())
