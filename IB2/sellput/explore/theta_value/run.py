"""按 manifest.parquet 的顺序逐批下载（每批一次 thetadl.main），可选同步到 HF bucket、核对后释放本地盘中文件。
python -B IB2/sellput/explore/theta_value/run.py [--priority P0 P1] [--sync] [--free] [--plan]

- 下载完全复用 download/thetadl.py：已缓存的块不联网，中断后重跑即续传。
- --sync：每批下完执行用户给定的命令 `uvx hf sync ./data hf://buckets/silverwolf-x/i`（在 IB2 目录，默认不删远端，排除 data/local/），
  再列出远端文件逐个核对大小；HF_TOKEN 从环境变量读。同步在后台线程里做，下一批照常下载；同时最多一个同步在跑。
- --free：核对通过后删除本批的盘中文件（分钟报价体积大，云端磁盘放不下全部），state.json 记下已同步、已释放，
  以后跳过这些批次。EOD / 持仓量体积小，始终留在本地供研究读取。
- state.json 只放在本目录，不进 data/。
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import manifest as M  # noqa: E402
from manifest import IB2, T  # noqa: E402

STATE = HERE / 'state.json'
BUCKET = 'silverwolf-x/i'
# 排除写到一半的临时文件、续传分片和 thetadl 的进程锁：同步时另一个下载进程可能还在写，锁文件对下载者没有用。
# data/local/ 只留本机（ib_<bar>），不同步 bucket；用小目录对真实 bucket 做 --dry-run 核对过，'local/*' 连同子目录一起排除。
SYNC = ['uvx', 'hf', 'sync', './data', f'hf://buckets/{BUCKET}', '--exclude', '*.tmp', '--exclude', '*.parts/*',
        '--exclude', '*.thetadl.lock', '--exclude', 'local/*']


def load_state() -> dict:
    return json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}


_STATE_LOCK = threading.Lock()


def save_state(state: dict):
    with _STATE_LOCK:                   # 后台同步线程与主线程都会写
        T._atomic_json(dict(state), STATE)


def batch_files(row) -> dict[str, int]:
    """本批在磁盘上的数据文件与覆盖说明（.nodata / .gaps.json），相对 IB2/data 的路径 → 字节数。"""
    out = {}
    for rel in json.loads(row['paths']):
        path = IB2 / rel
        for p in (path, path.with_suffix('.nodata'), path.with_suffix('.gaps.json')):
            if p.exists():
                out[str(p.relative_to(IB2 / 'data'))] = p.stat().st_size
    return out


def on_remote(row) -> dict[str, int] | None:
    """本批每个月块的数据文件或 .nodata 都已在 bucket 上时，返回远端文件（路径 → 字节）；否则 None。
    state.json 只在本机，容器回收后靠它判断已同步、已释放的批次，不重新下载。"""
    rels = [str((IB2 / r).relative_to(IB2 / 'data')) for r in json.loads(row['paths'])]
    remote = remote_sizes({str(Path(r).parent) for r in rels})
    found = {}
    for r in rels:
        hits = {f: remote[f] for f in (r, str(Path(r).with_suffix('.nodata')), str(Path(r).with_suffix('.gaps.json')))
                if f in remote}
        if not hits.keys() & {r, str(Path(r).with_suffix('.nodata'))}:
            return None
        found.update(hits)
    return found


STALLS, PAUSE = 3, 10


def download(row) -> bool:
    """跑一批；有失败块就重新登录再跑，已下的块和日分片直接续用。
    同一账户在别处登录会让本会话失效（Invalid session ID），thetadl 随即停止队列，不重新登录就再也请求不成功。
    2026-10-11 会话每次登录后 9–20 分钟就失效，一批 180 块要跑约 9 小时、重登二三十次，固定次数上限迟早用完；
    所以只要这一轮多下完了块就一直重试，连续 STALLS 轮没有新块才算失败。"""
    stalls, done = 0, len(batch_files(row))
    while T.main(M.argv(row)) != 0:
        now = len(batch_files(row))
        stalls = 0 if now > done else stalls + 1
        done = now
        if stalls >= STALLS:
            return False
        print(f'RETRY {row["batch"]}：有失败块（已有 {now} 个文件，连续 {stalls} 轮无新块），{PAUSE}s 后重新登录再跑',
              flush=True)
        time.sleep(PAUSE)
        T._CLIENT = None
    return True


def hf(args: list[str]) -> str:
    env = {**os.environ, 'UV_SYSTEM_CERTS': '1'}
    env.pop('UV_NATIVE_TLS', None)
    done = subprocess.run(args, cwd=IB2, env=env, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f'{" ".join(args)} 失败：{done.stderr[-500:]}')
    return done.stdout


def remote_sizes(prefixes: set[str]) -> dict[str, int]:
    sizes = {}
    for prefix in sorted(prefixes):
        listing = json.loads(hf(['uvx', 'hf', 'buckets', 'list', f'{BUCKET}/{prefix}', '-R', '--json']) or '[]')
        for item in listing:
            if item.get('type', 'file') == 'file':
                sizes[item['path']] = item['size']
    return sizes


def mismatched(files: dict[str, int]) -> dict[str, tuple]:
    remote = remote_sizes({str(Path(f).parent) for f in files})
    return {f: (size, remote.get(f)) for f, size in files.items() if remote.get(f) != size}


def sync_and_verify(files: dict[str, int]):
    """远端已有且大小一致就不再跑 hf sync（重跑时已上传的批次只列一次目录）。"""
    if not mismatched(files):
        return
    hf(SYNC)
    bad = mismatched(files)
    if bad:
        raise RuntimeError(f'HF 上缺文件或大小不符（本地, 远端）：{dict(list(bad.items())[:5])}')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--priority', nargs='+', default=None, help='只跑这些优先级，例如 P0 P1')
    ap.add_argument('--sync', action='store_true', help='每批下完同步到 HF 并核对')
    ap.add_argument('--free', action='store_true', help='同步核对后删除本批的盘中文件（需同时给 --sync）')
    ap.add_argument('--plan', action='store_true', help='只列出批次状态，不联网')
    a = ap.parse_args(argv)
    if a.free and not a.sync:
        ap.error('--free 必须和 --sync 一起用：没核对过远端就不能删本地')
    if not M.MANIFEST.exists():
        M.main()
    rows = pl.read_parquet(M.MANIFEST).sort('order')
    if a.priority:
        rows = rows.filter(pl.col('priority').is_in(a.priority))
    state = load_state()
    syncer = ThreadPoolExecutor(1)      # 上传与核对在后台，与下一批下载重叠
    pending = None

    def finish(row, files):
        """后台线程：同步、核对、按需释放本地，然后记进 state.json。"""
        sync_and_verify(files)
        entry = {'synced': True, 'files': files, 'freed': False}
        if a.free and row['endpoint'] in T.DAILY:
            for f in files:
                (IB2 / 'data' / f).unlink()
            entry['freed'] = True
        state[row['batch']] = entry
        save_state(state)
        print(f'synced {row["batch"]}：{len(files)} 个文件，{sum(files.values()) / 1e9:.2f} GB'
              f'{"，已释放本地" if entry["freed"] else ""}', flush=True)

    for row in rows.iter_rows(named=True):
        done = state.get(row['batch'], {})
        if done.get('synced') and (done.get('freed') or not a.free):
            print(f'skip {row["batch"]}：已同步', flush=True)
            continue
        if not done and not a.plan and a.free and row['endpoint'] in T.DAILY and (remote := on_remote(row)):
            state[row['batch']] = {'synced': True, 'files': remote, 'freed': True}
            save_state(state)
            print(f'skip {row["batch"]}：bucket 上已有全部 {len(remote)} 个文件', flush=True)
            continue
        if a.plan:
            print(f'{row["batch"]}：{row["blocks"]} 块，估算 {row["est_bytes"] / 1e9:.2f} GB，状态 {done or "未开始"}')
            continue
        print(f'== {row["batch"]} {row["start"]}..{row["end"]}，磁盘剩余 {shutil.disk_usage(IB2).free / 1e9:.1f} GB',
              flush=True)
        if not done.get('freed') and not download(row):
            print(f'FAIL {row["batch"]}：有失败块，本批不同步、不释放；重跑本脚本续传', flush=True)
            continue
        if not a.sync:
            continue
        if pending is not None:
            pending.result()            # 上一批的同步出错就在这里抛出，不再继续
        pending = syncer.submit(finish, row, batch_files(row))
    if pending is not None:
        pending.result()
    syncer.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
