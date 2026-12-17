"""Standard 订阅月下载机队列（issue #10，B 线）：按 manifest.BATCHES 的顺序逐批调用 thetadl.main，可选每批同步到 HF bucket 并核对。
python -B IB2/sellput/explore/theta_standard/run.py [--tier B0 B1 ...] [--only 批名 ...] [--sync] [--free] [--plan]
                                                    [--dry-run-sync] [--report]

- 下载完全复用 download/thetadl.py：已下的块跳过、盘中块逐日分片续传；中断后重跑本脚本即续传。
  一批返回码非 0（有失败块）时，只要这一轮多写出了文件就重新登录再跑，连续 STALLS 轮没有新文件才记失败、继续下一批。
- --sync：每批下完在后台线程按文件夹同步 data/extra → hf://buckets/silverwolf-x/i/extra（只增不删，排除 .thetadl.lock、
  *.parts/*、*.tmp），再列远端逐个核对本批文件的大小，不一致记进 state.json 并报错；下载不等同步（同步按批排队、同时只跑一个）；
  磁盘低于 MIN_FREE_GB 时才先等最早的未完成同步。
  HF_TOKEN 从环境变量读（hf CLI 自己读；没有就用 `hf auth login` 存的凭据）。
- --free：远端核对通过后删除本批写出的盘中文件（option_quote_*、option_quoteb_*、option_trade_quote、option_greeks1_*、option_greeks_eod），
  删前逐个再确认远端有、大小一致；EOD / OI 留在本地。须与 --sync 同用。
- --plan：不联网，列每批状态（未开 / 已下 / 已同步 / 已释放 / 失败）与 thetadl --plan 的块数和估算。
- --dry-run-sync：同步只跑 `hf buckets sync --dry-run` 打印计划，不核对、不释放、不改 state。
- 每批下载结束、每次同步核对结束都往本目录 progress.log 追加一行；--report 时同一行再发到 issue #10（gh 不可用只警告）。
- state.json、progress.log 只放在本目录，不进 data/（.gitignore 已挡住 explore 下的 .json / .log）。
"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]
sys.path.insert(0, str(IB2 / 'download'))
sys.path.insert(0, str(HERE))
import manifest as M
import thetadl as T
from paths import EXTRA

STATE = HERE / 'state.json'
LOG = HERE / 'progress.log'
ROOT = EXTRA                            # hive 数据根；单测改成临时目录
BUCKET, REMOTE = 'silverwolf-x/i', 'extra'
EXCLUDE = ['.thetadl.lock', '*.parts/*', '*.tmp']   # 2026-11-30 用小临时目录 --dry-run 核对过：三类都不上传
INTRADAY = ('option_quote_', 'option_quoteb_', 'option_trade_quote', 'option_greeks1_', 'option_greeks_eod')   # --free 可删的数据集（前缀）
ISSUE = '10'
STALLS, PAUSE = 3, 10
MIN_FREE_GB = 40                        # 磁盘低于此值才先等最早的未完成同步（--free 时同步完会释放本地文件）
LABEL = {None: '未开', 'downloaded': '已下', 'synced': '已同步', 'freed': '已释放', 'failed': '失败',
         'sync_failed': '同步失败'}

_LOCK = threading.Lock()                # 后台同步线程与主线程都写 state.json / progress.log


# ------------------------------------------------------------------ state 与进度

def load_state() -> dict:
    return json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}


def save_state(state: dict):
    with _LOCK:
        T._atomic_json(dict(state), STATE)


def note(state: dict, name: str, **kw):
    state[name] = {**state.get(name, {}), **kw, 'updated': f'{datetime.now():%Y-%m-%d %H:%M:%S}'}
    save_state(state)


def progress(line: str, report: bool = False):
    """progress.log 追加一行（带时间）；report 时再发到 issue #10，失败只警告。"""
    line = f'{datetime.now():%Y-%m-%d %H:%M:%S}  {line}'
    with _LOCK, LOG.open('a', encoding='utf-8') as f:
        f.write(line + '\n')
    print(line, flush=True)
    if report:
        comment(line)


def comment(line: str):
    if not shutil.which('gh'):
        print('WARN gh 不可用，进度只写 progress.log', flush=True)
        return
    try:
        done = subprocess.run(['gh', 'issue', 'comment', ISSUE, '--body', f'[下载机] {line}'], cwd=IB2,
                              capture_output=True, text=True, timeout=60)
        if done.returncode:
            print(f'WARN gh issue comment 失败：{done.stderr.strip()[-300:]}', flush=True)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'WARN gh issue comment 失败：{e}', flush=True)


def _gb(n: int) -> str:
    return f'{n / 1e9:.2f} GB'


def _dur(s: float) -> str:
    return f'{int(s // 3600)}h{int(s % 3600 // 60):02d}m{int(s % 60):02d}s'


# ------------------------------------------------------------------ 批次 → 块与文件

def argv(args: list[str]) -> list[str]:
    """manifest 的参数加上数据根（默认 data/extra，单测是临时目录）。"""
    return [*args, '--cache', str(ROOT)]


def plan(args: list[str]) -> tuple[list, list[str], str | None]:
    """复用 thetadl.main 的参数解析与 --plan：只解析、不联网。
    返回 (该批全部月块 Job, thetadl 打印的汇总行（不含逐块明细）, 参数错误；没有就是 None)。
    B11 的排名占位批（manifest.POOL_STEP）、B13 参考数据（manifest.REF_STEP）、B15 补 12 月（manifest.DEC_STEP）不是 thetadl 调用：只有云端队列（cloud.py）跑，这里按参数错误返回。"""
    if args[:1] == [M.POOL_STEP]:
        return [], [], 'B11 名单未排（云端队列 cloud.py 走到 B11-0 时排）'
    if args[:1] == [M.REF_STEP]:
        return [], [], 'B13 参考数据不是 thetadl 调用（云端队列 cloud.py 走到 B13 时起 refdata.py）'
    if args[:1] == [M.DEC_STEP]:
        return [], [], 'B15 补 12 月不是 thetadl 调用（云端队列 cloud.py 走到 B15 时起 dec.py）'
    jobs, real = [], T.plan_series

    def capture(*a, **kw):
        out = real(*a, **kw)
        jobs.extend(out)
        return out
    T.plan_series = capture
    buf, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            T.main(argv(args) + ['--plan'])
    except SystemExit as e:
        if e.code:
            lines = err.getvalue().strip().splitlines()
            return jobs, [], (lines[-1] if lines else f'thetadl 参数错误（退出码 {e.code}）')
    finally:
        T.plan_series = real
    return jobs, [s for s in buf.getvalue().splitlines() if s and not s.startswith('  ')], None


def batch_files(jobs) -> dict[str, int]:
    """本批在磁盘上的文件（相对数据根的 posix 路径 → 字节）：每块的月文件、.nodata、.gaps.json，
    以及 EOD / OI 被 hive.compact 并成的年区间文件。按"同目录、同规格前缀"认（文件名去掉末尾 YYYYMM.parquet）。"""
    out, seen = {}, set()
    for j in jobs:
        key = (j.path.parent, j.path.name[:-len('YYYYMM.parquet')])
        if key in seen:
            continue
        seen.add(key)
        folder, prefix = key
        if not folder.is_dir():
            continue
        for e in os.scandir(folder):
            if e.is_file() and e.name.startswith(prefix) and not e.name.endswith('.tmp') and e.name != '.thetadl.lock':
                out[Path(e.path).relative_to(ROOT).as_posix()] = e.stat().st_size
    return out


def is_intraday(rel: str) -> bool:
    return rel.split('/', 1)[0].startswith(INTRADAY)


# ------------------------------------------------------------------ 下载

def run_thetadl(args: list[str]) -> int:
    """一次 thetadl.main；参数错误（SystemExit）与异常都折成返回码，不让整个队列停下。"""
    try:
        return T.main(args) or 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    except Exception:
        traceback.print_exc()
        return 1


def download(name: str, args: list[str], jobs) -> int:
    """跑一批；有失败块就重新登录再跑（已下的块和日分片直接续用），连续 STALLS 轮没有新文件才放弃。"""
    stalls, done = 0, len(batch_files(jobs))
    while (rc := run_thetadl(argv(args))) != 0:
        now = len(batch_files(jobs))
        stalls = 0 if now > done else stalls + 1
        done = now
        if stalls >= STALLS:
            return rc
        print(f'RETRY {name}：返回码 {rc}（已有 {now} 个文件，连续 {stalls} 轮无新文件），{PAUSE}s 后重新登录再跑', flush=True)
        time.sleep(PAUSE)
        T._CLIENT = None
    return 0


# ------------------------------------------------------------------ HF

# ------------------------------------------------------------------ Hugging Face 调用（2026-12-18 根治 429）
# HF 按账户计「5 分钟固定窗口」的 API 次数（免费账户 1000 次 / 5 分钟，列目录、paths-info、xet 读写令牌、/batch 都算），
# 同一账户的下载队列、重压、补漏共用这一份额。2026-12-17 实测超额的元凶：上传线程每分钟整库 `hf buckets sync`（每次先把
# extra/ 十几万个文件分页列一遍）、再整数据集列一遍核对；重压每个 1 MB 小文件单独起 hf 进程下载、列两次目录、上传（各取一次
# 令牌）。Python 侧的 HTTP 调用遇 429 会自己按 RateLimit 等，hf_xet 取 xet 写令牌遇 429 直接报错，所以表现为「登记失败」。
# 改法：按需上传（只传要传的文件、只查这些路径，不列整库），重压按组批量下载 / 上传；所有 HF 调用遇限流等过一个窗口再试。
RATE_WINDOW = 300                 # HF 限流是 5 分钟固定窗口：等满一个窗口（加抖动）必然进入新窗口
HF_TRIES = 5                      # 连续限流最多等 4 个窗口（约 20+ 分钟）才放弃，交给调用方下一轮


def rate_limited(text: str) -> bool:
    t = str(text)
    return '429' in t or 'Too Many Requests' in t or 'Rate limited' in t or 'rate limit' in t.lower()


def hf_retry(call, what: str = 'HF 调用', tries: int | None = None, sleep=None, log=None):
    """跑 call()；遇限流（429）等一个窗口加 5–60 秒抖动再试，最多 tries 次；其它错误照抛。"""
    import random
    tries = tries or HF_TRIES
    sleep = sleep or time.sleep
    log = log or (lambda m: print(m, flush=True))
    for attempt in range(1, tries + 1):
        try:
            return call()
        except Exception as e:  # noqa: BLE001
            if attempt == tries or not rate_limited(f'{type(e).__name__} {e}'):
                raise
            wait = RATE_WINDOW + random.uniform(5, 60)
            log(f'HF 限流（{what}，第 {attempt} 次）：等 {wait:.0f}s 进入下一个窗口再试')
            sleep(wait)


def _hf_once(args: list[str]) -> str:
    env = {**os.environ, 'UV_SYSTEM_CERTS': '1'}
    env.pop('UV_NATIVE_TLS', None)
    limit = float(os.environ.get('THETA_HF_TIMEOUT', '3600'))
    try:
        done = subprocess.run(args, cwd=IB2, env=env, capture_output=True, text=True, encoding='utf-8', timeout=limit)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f'{" ".join(args)} 超过 {limit:.0f}s 未完成') from e
    if done.returncode:
        raise RuntimeError(f'{" ".join(args)} 失败：{done.stderr[-500:]}')
    return done.stdout


def hf(args: list[str]) -> str:
    """跑一条 uvx hf 命令；遇限流按窗口退避重试（hf_retry）；其它失败或超过 THETA_HF_TIMEOUT 秒（默认 3600，下载机经代理时
    同步卡死过近 2 小时）抛 RuntimeError。"""
    return hf_retry(lambda: _hf_once(args), what=' '.join(args[2:4]))


class RetryApi:
    """HfApi 的替身：每个方法都套 hf_retry（遇限流等一个窗口再试）；返回生成器的（paths-info、列目录）在重试里先展开成列表，
    免得翻页翻到一半撞上 429 漏掉后半。repair / verify_gaps / 删旧文件这些进程内调用都经它。"""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def call(*a, **kw):
            def once():
                out = target(*a, **kw)
                return list(out) if inspect.isgenerator(out) else out
            return hf_retry(once, what=name)
        return call


_API = None


def api() -> RetryApi:
    """进程内共用一个 HfApi（套 RetryApi）；runner 的 venv 平时只装下载依赖，缺 huggingface_hub 就装。"""
    global _API
    if _API is None:
        try:
            import huggingface_hub  # noqa: F401
        except ImportError:
            subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, 'huggingface_hub'], check=True)
        from huggingface_hub import HfApi
        _API = RetryApi(HfApi())
    return _API


def paths_info(paths) -> dict[str, tuple[int, str, float]]:
    """只查给定的 bucket 路径（每 1000 个一次请求，不存在的不返回）：路径 → (字节, xet_hash, mtime 秒)。"""
    paths = sorted(set(paths))
    if not paths:
        return {}
    items = api().get_bucket_paths_info(BUCKET, paths)
    return {it.path: (it.size, getattr(it, 'xet_hash', '') or '', it.mtime.timestamp() if getattr(it, 'mtime', None) else 0.0)
            for it in items if getattr(it, 'type', 'file') == 'file'}


def upload(pairs) -> int:
    """(本地文件或 bytes, bucket 路径) 一次批量上传：每 1000 个文件取一次 xet 写令牌、一次 /batch。返回上传个数。"""
    pairs = [(str(a) if isinstance(a, Path) else a, b) for a, b in pairs]
    if pairs:
        api().batch_bucket_files(BUCKET, add=pairs)
    return len(pairs)


def fetch(pairs) -> None:
    """(bucket 路径, 本地文件) 一次批量下载：一次 paths-info、一次元数据、一个 xet 读令牌。远端没有的跳过。"""
    pairs = [(a, str(b)) for a, b in pairs]
    for _, b in pairs:
        Path(b).parent.mkdir(parents=True, exist_ok=True)
    if pairs:
        api().download_bucket_files(BUCKET, pairs)


def sync_cmd(dry_run: bool = False) -> list[str]:
    """整个数据根按文件夹同步（AGENTS 八：不逐文件 upload；只增不删，已传的自动跳过）。"""
    cmd = ['uvx', 'hf', 'buckets', 'sync', str(ROOT), f'hf://buckets/{BUCKET}/{REMOTE}']
    for pat in EXCLUDE:
        cmd += ['--exclude', pat]
    return cmd + (['--dry-run'] if dry_run else [])


def sync(dry_run: bool = False) -> str:
    return hf(sync_cmd(dry_run))


def remote_sizes(files) -> dict[str, int]:
    """列远端：按 <数据集>/underlying=<SYM> 一次（比逐月目录少得多），返回相对数据根的路径 → 字节。"""
    prefixes = {'/'.join(f.split('/')[:2]) for f in files}
    sizes, head = {}, f'{REMOTE}/'
    for prefix in sorted(prefixes):
        listing = json.loads(hf(['uvx', 'hf', 'buckets', 'list', f'{BUCKET}/{REMOTE}/{prefix}', '-R', '--json']) or '[]')
        for item in listing:
            if item.get('type', 'file') == 'file' and item['path'].startswith(head):
                sizes[item['path'][len(head):]] = item['size']
    return sizes


def free(files: dict[str, int], remote: dict[str, int]) -> list[str]:
    """删本批的盘中 parquet：删前逐个确认远端有且与本地当前大小一致；EOD / OI、.nodata、.gaps.json 不删。"""
    gone = []
    for rel in sorted(files):
        p = ROOT / rel
        if not (is_intraday(rel) and rel.endswith('.parquet') and p.is_file()):
            continue
        if remote.get(rel) != p.stat().st_size:
            raise RuntimeError(f'{rel}：远端 {remote.get(rel)} 与本地 {p.stat().st_size} 字节不一致，不删')
        p.unlink()
        gone.append(rel)
    return gone


# ------------------------------------------------------------------ 主流程

def select(tiers, only) -> list[tuple[str, str, list[str]]]:
    rows = M.BATCHES
    if tiers:
        bad = set(tiers) - {t for _, t, _ in rows}
        if bad:
            raise SystemExit(f'没有这些档：{sorted(bad)}（可选 {M.TIERS}）')
        rows = [r for r in rows if r[1] in tiers]
    if only:
        bad = set(only) - {n for n, _, _ in M.BATCHES}
        if bad:
            raise SystemExit(f'没有这些批：{sorted(bad)}')
        rows = [r for r in rows if r[0] in only]
    return [r for r in rows if r[0] not in M.PAUSED or (only and r[0] in only)]   # 暂停的批只在 --only 点名时跑


def show_plan(rows, state):
    total = 0
    for name, tier, args in rows:
        jobs, lines, err = plan(args)
        if err:
            lines = [f'参数错误，thetadl 不接受：{err}']
        e = state.get(name, {})
        todo = [j for j in jobs if not j.done()]
        est = sum(T.estimate(j)[2] for j in todo)
        total += est
        extra = f'，{e["files"]} 个文件 {_gb(e["bytes"])}' if e.get('files') is not None else ''
        print(f'{name:6} {tier} [{LABEL.get(e.get("status"), e.get("status"))}{extra}]  thetadl {" ".join(args)}')
        for s in lines:
            print(f'         {s}')
    print(f'共 {len(rows)} 批；未下块估算合计约 {_gb(total)}（thetadl 估算按每天合约数上沿，偏多）')


def free_gb() -> float:
    return shutil.disk_usage(ROOT if ROOT.exists() else IB2).free / 1e9


def wait_disk(pending: list):
    """磁盘低于 MIN_FREE_GB 时，按提交顺序等未完成的同步，直到够用或没有可等的。"""
    for fut in pending:
        if free_gb() >= MIN_FREE_GB:
            return
        if not fut.done():
            print(f'磁盘剩余 {free_gb():.1f} GB < {MIN_FREE_GB} GB：先等一个同步完成', flush=True)
            fut.result()


def main(argv_=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tier', nargs='+', default=None, help=f'只跑这些档，可选 {" ".join(M.TIERS)}')
    ap.add_argument('--only', nargs='+', default=None, help='只跑这些批，例如 B0-1 B3-2')
    ap.add_argument('--sync', action='store_true', help='每批下完同步到 HF bucket 并核对远端大小')
    ap.add_argument('--free', action='store_true', help='远端核对通过后删除本批的盘中文件（须同时给 --sync）')
    ap.add_argument('--plan', action='store_true', help='只列各批状态与 thetadl 估算，不联网')
    ap.add_argument('--dry-run-sync', action='store_true', help='同步只跑 hf --dry-run 打印计划，不核对、不释放')
    ap.add_argument('--report', action='store_true', help='进度行同时用 gh 评论到 issue #10')
    a = ap.parse_args(argv_)
    if a.free and not a.sync:
        ap.error('--free 必须和 --sync 一起用：没核对过远端就不能删本地')
    if a.free and a.dry_run_sync:
        ap.error('--free 不能和 --dry-run-sync 一起用')
    rows = select(a.tier, a.only)
    state = load_state()
    if a.plan:
        show_plan(rows, state)
        return 0
    syncing = a.sync or a.dry_run_sync
    syncer = ThreadPoolExecutor(1)      # 上传与核对在后台按批排队、逐个做；下载不等同步
    pending, failed = [], []

    def finish(name, jobs):
        """后台线程：同步、核对、按需释放；结果记进 state.json 与 progress.log。异常只记录，不停队列。"""
        t0 = time.time()
        try:
            if a.dry_run_sync:
                print(f'== {name} 同步计划（--dry-run）：\n{sync(dry_run=True)}', flush=True)
                return
            sync()
            files = batch_files(jobs)
            remote = remote_sizes(files)
            bad = {f: (n, remote.get(f)) for f, n in files.items() if remote.get(f) != n}
            if bad:
                note(state, name, status='sync_failed', error=f'{len(bad)} 个文件远端缺失或大小不符', mismatch=dict(list(bad.items())[:20]))
                progress(f'{name} 同步 失败：{len(bad)} / {len(files)} 个文件远端缺失或大小不符（本地, 远端）'
                         f'{dict(list(bad.items())[:3])}，用时 {_dur(time.time() - t0)}', a.report)
                failed.append(name)
                return
            note(state, name, status='synced', files=len(files), bytes=sum(files.values()), error=None, mismatch=None)
            msg = f'{name} 同步 ok：{len(files)} 个文件 {_gb(sum(files.values()))} 远端核对一致'
            if a.free:
                gone = free(files, remote)
                note(state, name, status='freed', freed=len(gone))
                msg += f'，已释放本地盘中文件 {len(gone)} 个'
            progress(f'{msg}，用时 {_dur(time.time() - t0)}', a.report)
        except Exception as e:
            note(state, name, status='sync_failed', error=str(e)[-500:])
            progress(f'{name} 同步 失败：{str(e)[-300:]}，用时 {_dur(time.time() - t0)}', a.report)
            failed.append(name)

    try:
        for name, tier, args in rows:
            st = state.get(name, {}).get('status')
            if st == 'freed' or (st == 'synced' and not a.free) or (st in ('downloaded', 'synced', 'sync_failed')
                                                                     and not syncing):
                print(f'skip {name}：{LABEL.get(st, st)}', flush=True)
                continue
            jobs, _, err = plan(args)
            if err:                     # 参数过不了 thetadl 的解析：重试也没用，直接记失败
                note(state, name, status='failed', rc=2, error=err)
                progress(f'{name} 下载 rc=2：thetadl 参数错误 {err}', a.report)
                failed.append(name)
                continue
            if st not in ('downloaded', 'synced', 'sync_failed'):
                wait_disk(pending)
                print(f'== {name}（{tier}）thetadl {" ".join(args)}；磁盘剩余 {shutil.disk_usage(ROOT if ROOT.exists() else IB2).free / 1e9:.1f} GB',
                      flush=True)
                t0 = time.time()
                rc = download(name, args, jobs)
                files = batch_files(jobs)
                note(state, name, status='downloaded' if rc == 0 else 'failed', rc=rc, files=len(files),
                     bytes=sum(files.values()))
                progress(f'{name} 下载 rc={rc}：{len(files)} 个文件 {_gb(sum(files.values()))}，用时 {_dur(time.time() - t0)}',
                         a.report)
                if rc != 0:
                    print(f'FAIL {name}：有失败块，本批不同步、不释放；重跑本脚本续传', flush=True)
                    failed.append(name)
                    continue
            if not syncing:
                continue
            pending.append(syncer.submit(finish, name, jobs))
    finally:
        for fut in pending:
            fut.result()
        syncer.shutdown()
    if failed:
        print(f'本次失败的批：{" ".join(failed)}（重跑本脚本续传）', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
