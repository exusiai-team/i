"""ThetaData 下载队列（issue #10）：按 manifest 顺序续传，边下边传边删，一轮跑满时间预算就交给下一轮。
python -B IB2/sellput/explore/theta_standard/cloud.py [--tier B1 B2 ...] [--only 批名 ...] [--budget-min 320] [--report] [--local]

两种跑法（同一 ThetaData 账户只能一个会话，二选一）：
- GitHub Actions（theta-queue.yml，2026-12-01 起停用）：一次性 runner，没写完月份的日分片每 PARTS_EVERY 秒、收尾各推一次 bucket _parts。
- --local（下载机 DESKTOP-4KEIUAR，2026-12-01 起）：盘留着，日分片就留在本地 .parts，不推 _parts（省上行）；
  开跑拉回一次 _parts（接上 Actions 留下的）后清空远端。下载机网络走 mihomo TUN，不设代理变量。
  启动见同目录 local_queue.cmd（--zstd-level 19：下载机直接压 19、不登记；Actions 的 theta-recompress 只消化存量 zstd 3）。

进度的正本是 bucket（runner 每轮都是新机器）：块的月文件或 .nodata 在远端就算完成，同分区有盖住它的超集也算
（thetadl.remote_covered；bucket 里被超集覆盖的子集已删），thetadl 用 --skip-remote 跳过。
EOD / OI（hive.COMPACT）会被 hive.compact 并成年区间文件、当年每月重写：开跑前先把远端已有的这些目录拉回本地，
否则新几个月会并出只含新月份的年文件，同步时覆盖远端完整的那份。拉不回来就跳过本批（宁可少下，不覆盖）。

三条线程互不等待：
- 下载：逐批起 thetadl 子进程；有失败块就重新登录再跑，连续 run.STALLS 轮没有新完成的块记失败、跳到下一批。
- 上传：每 SYNC_EVERY 秒按文件夹同步数据根（与 run.py 同命令与排除），列远端逐个核对大小，一致的盘中 parquet 立即删本地；
  EOD / OI、.nodata、.gaps.json 留着（小，且年文件还要并）。
- 监控：每 TICK 秒一行 tqdm 风格进度打到日志，并原地更新 issue #10 的一条状态评论（外部观察窗口，--report 时）。
磁盘保护：剩余 < PAUSE_GB 暂停下载子进程（SIGSTOP），上传释放到 > RESUME_GB 再继续（SIGCONT）。
内存 / 卡住保护（guard 线程，每 GUARD_EVERY 秒）：可用内存 < MEM_LOW_GB，或子进程 STALL_S 秒没有一行输出（它每 300 秒打一行诊断），
就 terminate 它，走下载线程原有的「返回码非 0 → 重新登录再跑」：日分片与月文件都是原子写，只丢在途的那几天。
2026-12-02 run 46689643733 在 NDXP 五千万行级的块上「runner lost communication」、状态评论死前 45 分钟就不动了（疑似内存饿死）。
时间预算：到 --budget-min 停下载（SIGTERM；没写成月文件的日分片留在 .parts，不上传，下一轮重下那个月），
做最后一次同步、核对、释放后退出。全部批次都完成写 ALL_DONE（workflow 据此停掉自己）。
同一 ThetaData 账户只能一个会话：workflow 用 concurrency 串行，下载机不能同时跑下载。
补漏插空（2026-12-13 用户定）：正式下载期间 theta-repair 链停用，每轮开头 repair_sweep 补一会儿；全部批次完成后
resume_repair 重新打开 theta-repair 并派一轮。B11 名单：每轮开跑 pull_pool 拉回，没有名单时占位批 B11-0 起 pool.py 排。
B13 参考数据（利率 2016 起、分红与拆股）：每轮开跑 pull_ref 拉回汇总，没有时占位批 B13 起 refdata.py 一次下完。
B15 补 2026-12（订阅 12 月底停）：每轮开跑 pull_dec 拉回进度，占位批 B15 起 dec.py 把新走完的日子按全部规格下成月内短块，存 bucket partial/。
"""
from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 manifest、thetadl）
import hive  # noqa: E402

T, M = R.T, R.M
THETADL = R.IB2 / 'download' / 'thetadl.py'
POOL = HERE / 'pool.py'
REF = HERE / 'refdata.py'
DEC = HERE / 'dec.py'
DEC_LAST_DAY = date.fromisoformat(M.DEC_LAST)
# thetadatadx 用最新版（用户 2026-12-01 定、2026-12-13 重申；下载机已是 0.11.0）。workflow（main 上）装的是 0.10.0，
# main 不动：Actions 上每轮开头先把 runner 的 venv 换成这一版，再碰 ThetaData。0.11.0 只改了当天数据的两个默认参数、
# 加了分红 / 拆股接口，历史数据的请求与返回列不变。
TDX_VERSION = '0.11.0'
SYNC_EVERY = 180         # 上传线程两次同步的间隔（秒）；2026-12-18 由 60 放宽：每次同步要取一次 xet 写令牌，见 run.py 的 429 说明
PARTS_EVERY = 180        # 上传线程把没写完月份的日分片增量推到 bucket _parts 的间隔（秒）：任何中断最多丢这么久
TICK = 60                # 监控一行进度、更新一次状态评论的间隔（秒）
PAUSE_GB, RESUME_GB = 10, 20
MEM_LOW_GB = 2.0        # 可用内存低于这个就重启下载子进程（runner 16 GB；重启释放 SDK 缓冲与碎片，进度在盘上）
STALL_S = 900           # 下载子进程这么久没有任何输出算卡住（诊断行每 300 秒一行，NDXP 一块约 10 分钟）
GUARD_EVERY = 5         # guard 线程的检查间隔（秒）：内存涨起来很快，不能等监控的 60 秒
MARK = '<!-- theta-cloud-status -->'
LOG_MARK = '<!-- theta-cloud-log -->'   # 记录评论：批次完成、测速结果都追加到这一条里，不另发评论（2026-12-01 刷屏后改）
REPAIR_MARK = '<!-- theta-repair-status -->'   # theta-repair 的实时状态评论（每 TICK 秒原地改）
REPAIR_LOG_MARK = '<!-- theta-repair-log -->'  # theta-repair 每轮一行的记录评论（与下载队列的记录分开，免得刷掉批次记录）
LOG_LIMIT = 60000                        # GitHub 评论上限 65536 字符；超了从最早的记录截掉
DONE_FLAG = HERE / 'ALL_DONE'
PROBE_FLAG, PROBE_LIMIT = HERE / 'PROBE_ONCE', 360   # 有这个文件就在开跑前测速一次（见 probe()）
BJ = timezone(timedelta(hours=8))
ZSTD = 3                 # 盘中月文件的 zstd 级别（thetadl --zstd-level）；不是 19 时登记到 META，由 recompress.py 并行重压成 19
PARTS = '_parts'          # bucket 根下：没写完的月份的 .parts 日分片（每轮收尾镜像，下一轮拉回续下）
META = '_meta/zstd3'     # bucket 里的登记目录（只增）：每行「相对数据根路径 \t xet_hash」
HASHES: dict[str, str] = {}   # remote_index 顺带记下的远端 xet_hash
INTENTS: set[str] = set()     # 本进程已登记「将以 zstd 3 上传」意向的路径（两阶段登记的第一步，见 upload_pass）
LOCAL = False            # --local：下载机常驻跑（日分片留本地，不推 _parts）
REPORT = False           # --report：上传线程删旧文件时也往 issue 记录评论追加一行

try:
    import psutil  # 可选：Windows 没有 /proc 与 SIGSTOP，用它算 CPU / 网速、暂停下载子进程
except ImportError:      # pragma: no cover
    psutil = None


def src() -> str:
    """评论与状态里标明是谁在跑。"""
    return '本机' if LOCAL else 'Actions'


def rel(p: Path) -> str:
    return p.relative_to(R.ROOT).as_posix()


def bar(done: int, total: int, width: int = 20) -> str:
    n = 0 if total <= 0 else min(width, round(width * done / total))
    return '█' * n + '░' * (width - n)


def hms(s: float) -> str:
    s = max(0, int(s))
    return f'{s // 3600}h{s % 3600 // 60:02d}m' if s < 86400 else f'{s / 86400:.1f}d'


def remote_index(datasets) -> dict[str, int]:
    """远端文件（相对数据根 → 字节），按数据集各列一次。数据集还不存在算空；其它失败抛出（调用方决定怎么退）。"""
    out = {}
    for d in sorted(datasets):
        try:
            items = json.loads(R.hf(['uvx', 'hf', 'buckets', 'list', f'{R.BUCKET}/{R.REMOTE}/{d}', '-R', '--json']) or '[]')
        except RuntimeError as e:
            if re.search(r'not found|404|does not exist', str(e), re.I):
                continue
            raise
        head = f'{R.REMOTE}/'
        for it in items:
            if it.get('type', 'file') == 'file' and it['path'].startswith(head):
                out[it['path'][len(head):]] = it['size']
                HASHES[it['path'][len(head):]] = it.get('xet_hash', '')
    return out


def scan() -> dict[str, int]:
    """数据根下已写成的文件（相对路径 → 字节）：跳过 .parts 分片目录、.tmp、会话锁。"""
    out = {}
    for top, dirs, files in os.walk(R.ROOT):
        dirs[:] = [d for d in dirs if not d.endswith('.parts')]
        for f in files:
            if f.endswith('.tmp') or f == '.thetadl.lock':
                continue
            p = Path(top) / f
            try:
                out[rel(p)] = p.stat().st_size
            except OSError:
                pass
    return out


class State:
    def __init__(self, budget_s: float):
        self.lock = threading.Lock()
        self.t0, self.budget_s = time.time(), budget_s
        self.repairs = 0          # 空档补漏跑了几遍
        self.step, self.step_line = '', ''   # 占位批（排名单、补 12 月、参考数据）在做什么、它最近一行进度
        self.stop, self.dl_done, self.all_done = threading.Event(), threading.Event(), threading.Event()
        self.proc: subprocess.Popen | None = None
        self.paused = False
        self.batches: dict[str, list] = {}           # 批名 → [已完成块, 总块, 状态, 每块估算字节]
        self.current = None
        self.run_blocks = 0                          # 本轮新完成的块
        self.run_est = 0.0                           # 本轮新完成块的估算字节（ETA 用）
        self.dl_seconds = 0.0                        # 下载子进程累计运行秒数（不含列远端、拉回 EOD/OI）
        self.proc_t0 = 0.0
        self.proc_last = 0.0                         # 下载子进程最近一行输出的时间（guard 判卡住）
        self.restarts = {'内存': 0, '卡住': 0}         # guard 重启下载子进程的次数
        self.up_files = self.up_bytes = self.freed = self.freed_bytes = 0
        self.syncs = self.sync_fail = 0
        self.last_sync = None
        self.errors: list[str] = []
        self.recent: list[str] = []                  # 最近几块：标的、月份、行数、用时
        self.diag = ''                               # 诊断：CPU 占用、在下的块（.parts）
        self.sdk = ''                                # thetadl 最近一行「诊断」：槽占用、每次耗时、行/秒（见 tdxclient.Meter）
        self.parts_saved = None                      # 最近一次把日分片推到 bucket _parts 的时间
        self.parts_clean = False                     # 开跑时拉回上一轮日分片成功（收尾才敢 --delete 远端）
        self.complete = True                         # 下载线程把每一批都做完（没被预算 / 失败打断）

    def error(self, msg: str):
        line = f'{datetime.now(BJ):%H:%M} {msg}'
        print(f'WARN {msg}', flush=True)
        with self.lock:
            self.errors = (self.errors + [line])[-5:]


# ------------------------------------------------------------------ 下载线程

def overview(rows, st: State):
    """开跑先把每批的块数与远端已完成数排出来（不联网解析 + 每个数据集列一次远端），给总进度和 ETA 用。"""
    plans = {}
    for name, _, args in rows:
        jobs, _, err = R.plan(args) if not M.is_script(args) else ([], [], None)
        plans[name] = (jobs, err)
    datasets = {rel(j.path).split('/', 1)[0] for jobs, _ in plans.values() for j in jobs}
    remote = remote_index(datasets)
    st.parts_clean = restore_parts(remote, st) >= 0
    if LOCAL and st.parts_clean:
        clear_remote_parts(st)
    by_dir = T.index_dirs(remote)
    for name, (jobs, err) in plans.items():
        step = dict((n, a) for n, _, a in rows)[name][:1]
        if step == [M.POOL_STEP]:
            st.batches[name] = [0, 1, '待排名单', 0.0]
            continue
        if step in ([M.REF_STEP], [M.DEC_STEP]):
            st.batches[name] = [0, 1, '待下', 0.0]
            continue
        left = [j for j in jobs if not _remote_done(j, by_dir) and not j.done()]
        est = sum(T.estimate(j)[2] for j in jobs) / max(1, len(jobs))
        st.batches[name] = [len(jobs) - len(left), len(jobs), '参数错误' if err else ('完成' if not left else '待下'), est]
    return plans


def _remote_done(j, by_dir) -> bool:
    """远端已有本块，或同分区有盖住它的超集（thetadl.remote_covered）。by_dir = T.index_dirs(remote)。"""
    return T.remote_covered(j, rel(j.path), by_dir)


# ------------------------------------------------------------------ 跨轮续传没写完的月份
# 盘中块按天落 .parts 日分片、整月下完才写月文件；一轮到点（或被取消）时没写完的月份以前整月作废、下一轮重下
# （1 秒报价带一个月几十分钟到几小时，2026-12-01 一次取消就丢了 8 块 6.6 GB）。现在收尾时把还在的 .parts
# 镜像到 bucket 的 PARTS（sync --delete：远端只留当前没写完的），开跑时拉回原位；thetadl 见到已有日分片就跳过那天。

def _stash() -> Path:
    return R.ROOT.parent / 'parts_stash'


def _partdirs(base: Path) -> list[Path]:
    """base 下的 <月文件>.parts 目录（里面是按任务身份哈希分的子目录）。"""
    out = []
    for top, dirs, _ in os.walk(base):
        if top.endswith('.parts'):
            out.append(Path(top))
            dirs[:] = []
    return sorted(out)


def restore_parts(remote, st: State) -> int:
    """把上一轮没写完的日分片拉回数据根（月文件或 .nodata 远端已有的跳过）。返回拉回的任务目录数；拉取失败返回 -1。"""
    stash = _stash()
    shutil.rmtree(stash, ignore_errors=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'sync', f'hf://buckets/{R.BUCKET}/{PARTS}', str(stash)])
    except RuntimeError as e:
        print(f'WARN 拉回上一轮的日分片失败（本轮收尾不清远端）：{str(e)[-200:]}', flush=True)
        return -1
    n = 0
    for d in _partdirs(stash) if stash.exists() else []:
        r = d.relative_to(stash)
        if r.with_suffix('.parquet').as_posix() in remote or r.with_suffix('.nodata').as_posix() in remote:
            continue
        for h in sorted(d.iterdir()):
            target = R.ROOT / r / h.name
            if h.is_dir() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(h), str(target))
                n += 1
    shutil.rmtree(stash, ignore_errors=True)
    if n:
        print(f'拉回上一轮没写完的月份：{n} 个任务的日分片', flush=True)
    return n


def clear_remote_parts(st: State) -> bool:
    """--local：拉回成功后清空 bucket 的 PARTS（用空目录 sync --delete）。本机不再往 PARTS 推，不清的话每轮开跑都要
    把远端整份（2026-12-01 是 14.5 GB，几乎全是月份已写完的残留）再下一遍。清失败只告警，下一轮再清。"""
    empty = R.ROOT.parent / 'parts_empty'
    shutil.rmtree(empty, ignore_errors=True)
    empty.mkdir(parents=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'sync', str(empty), f'hf://buckets/{R.BUCKET}/{PARTS}', '--delete'])
        print(f'本机模式：已清空 bucket {PARTS}（日分片留本地 .parts）', flush=True)
        return True
    except RuntimeError as e:
        st.error(f'清空 bucket {PARTS} 失败（下一轮再清）：{str(e)[-200:]}')
        return False
    finally:
        shutil.rmtree(empty, ignore_errors=True)


def checkpoint_parts(st: State) -> int:
    """下载中途（上传线程每 PARTS_EVERY 秒）：把数据根里所有已写成的日分片硬链接进 parts_link 暂存目录，增量推到 bucket 的
    PARTS（不带 --delete、不挪原文件、不占额外磁盘）。任何时候中断（取消、runner 挂掉）最多丢最近一个间隔加在途的那几天。
    日分片是原子改名写成的，写成后不再变；.tmp 不链。返回链接的文件数；推送失败只告警，下个间隔再推。"""
    link = R.ROOT.parent / 'parts_link'
    shutil.rmtree(link, ignore_errors=True)
    n = 0
    for d in _partdirs(R.ROOT) if R.ROOT.exists() else []:
        for top, _, files in os.walk(d):
            for f in files:
                if f.endswith('.tmp'):
                    continue
                src = Path(top) / f
                dst = link / src.relative_to(R.ROOT)
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(src, dst)
                except OSError:
                    try:
                        shutil.copy2(src, dst)          # 不支持硬链接的文件系统（测试 / Windows 某些盘）退回复制
                    except OSError:
                        continue                        # 刚被 thetadl 写完月文件删掉的分片
                n += 1
    if n:
        try:
            R.hf(['uvx', 'hf', 'buckets', 'sync', str(link), f'hf://buckets/{R.BUCKET}/{PARTS}', '--exclude', '*.tmp'])
            with st.lock:
                st.parts_saved = time.time()
        except RuntimeError as e:
            print(f'WARN 中途推送日分片失败（下个间隔再推）：{str(e)[-200:]}', flush=True)
    shutil.rmtree(link, ignore_errors=True)
    return n


def stash_parts(st: State, clean: bool) -> int:
    """收尾（下载子进程已退出）：把数据根里还在的 .parts 挪进暂存目录，镜像到 bucket 的 PARTS。
    clean=False（开跑时没拉回成功）时不加 --delete，免得删掉远端还没拉回过的分片。返回推送的 .parts 目录数。"""
    stash = _stash()
    shutil.rmtree(stash, ignore_errors=True)
    stash.mkdir(parents=True)
    dirs = _partdirs(R.ROOT) if R.ROOT.exists() else []
    for d in dirs:
        target = stash / d.relative_to(R.ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(d), str(target))
    cmd = ['uvx', 'hf', 'buckets', 'sync', str(stash), f'hf://buckets/{R.BUCKET}/{PARTS}', '--exclude', '*.tmp']
    try:
        R.hf(cmd + (['--delete'] if clean else []))
        print(f'没写完的月份：{len(dirs)} 个 .parts 已推到 {PARTS}，下一轮续下', flush=True)
    except RuntimeError as e:
        st.error(f'推送没写完的日分片失败（下一轮重下这些月）：{str(e)[-200:]}')
    return len(dirs)


def hydrate(dirs, remote, st: State) -> bool:
    """把远端已有的 EOD / OI 目录拉回本地（年区间文件要在本地才能接着并）；任何一个失败返回 False。"""
    for d in sorted(dirs):
        if not any(k.startswith(d + '/') for k in remote):
            continue
        try:
            R.hf(['uvx', 'hf', 'buckets', 'sync', f'hf://buckets/{R.BUCKET}/{R.REMOTE}/{d}', str(R.ROOT / d)])
        except RuntimeError as e:
            st.error(f'拉回 {d} 失败：{str(e)[-200:]}')
            return False
        drop_local_superseded(rel(p) for p in (R.ROOT / d).rglob('*') if p.is_file())   # 远端残留拉回来不留在本地
    return True


def run_thetadl(name, args, skip: Path, base: int, est: float, st: State, cmd: list[str] | None = None) -> int:
    cmd = cmd or [sys.executable, '-B', str(THETADL), *R.argv(args), '--skip-remote', str(skip), '--zstd-level', str(ZSTD)]
    p = subprocess.Popen(cmd, cwd=R.IB2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding='utf-8', errors='replace', bufsize=1, env={**os.environ, 'PYTHONUNBUFFERED': '1'})
    t0 = time.time()
    with st.lock:
        st.proc, st.proc_t0, st.proc_last = p, t0, t0
    for line in p.stdout:
        line = line.rstrip()
        if not line or 'buffered .await' in line:
            continue
        st.proc_last = time.time()
        print(line, flush=True)
        m = re.match(r'\[(\d+)/(\d+)\]', line)
        if m:
            with st.lock:
                if cmd is None:         # 占位批（补 12 月等）只算 1 块，进度另看 step_line
                    st.batches[name][0] = base + int(m.group(1))
                st.run_blocks += 1
                st.run_est += est
                r = re.search(r'\] (\S+) (\S+) rows=(\d+) ([\d.]+)s', line)
                if r:
                    st.recent = (st.recent + [f'{r.group(1)} {r.group(2)[:7]} {int(r.group(3)) / 1e6:.1f}M行 {float(r.group(4)):.0f}s'])[-3:]
        elif re.match(r'(全程)?诊断 ', line):
            with st.lock:
                st.sdk = line
        elif line.startswith('FAIL '):
            st.error(f'{name} {line[5:160]}')
        if cmd is not None and not line.startswith(('[', ' ', 'WARN', 'Hint')):
            with st.lock:
                st.step_line = line[:160]
    rc = p.wait()
    with st.lock:
        st.proc = None
        st.dl_seconds += time.time() - t0
    return rc


def downloader(rows, plans, st: State, report: bool):
    skip = R.IB2 / 'temp' / 'cloud_skip.txt'
    skip.parent.mkdir(parents=True, exist_ok=True)
    try:
        for name, _, args in rows:
            if st.stop.is_set():
                st.complete = False
                break
            jobs, err = plans[name]
            if err:
                st.error(f'{name} 参数错误：{err}')
                st.complete = False
                continue
            if st.batches[name][2] == '完成':
                continue
            if args[:1] in ([M.REF_STEP], [M.DEC_STEP]):
                # B13 参考数据：起 refdata.py 一次下完（占会话，约 150 个小请求）；B15：起 dec.py 把 12 月新走完的日子补进来。
                # 完不完都接着下后面的批
                script, what, summary = (REF, '参考数据', ref_summary) if args[:1] == [M.REF_STEP] else (DEC, '补 12 月', dec_summary)
                with st.lock:
                    st.current = name
                    st.batches[name][2] = '下载中'
                    st.step, st.step_line = what, ''
                t0 = time.time()
                rc = run_thetadl(name, args, skip, 0, 0.0, st, cmd=[sys.executable, '-B', str(script)])
                if st.stop.is_set():
                    st.batches[name][2] = '待续（本轮时间到）'
                    st.complete = False
                    break
                if rc == 0:
                    st.batches[name][0:3] = [1, 1, '完成']
                    msg = f'{name} {what}：{summary()}，用时 {hms(time.time() - t0)}'
                    print(msg, flush=True)
                    if report:
                        log_append(f'- {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] {msg}')
                else:
                    st.batches[name][2] = '失败'
                    st.complete = False
                    st.error(f'{name} {what}失败（返回码 {rc}），下一轮接着下')
                continue
            if args[:1] == [M.POOL_STEP]:
                # B11 名单：起 pool.py 排（占会话）；排完本轮不再往下（后面的批按旧计划排的），下一轮按名单展开 B11
                with st.lock:
                    st.current = name
                    st.batches[name][2] = '排名单中'
                    st.step, st.step_line = '重排扩池名单（不是下载，每个抽样日约 6000 个代码各问一次当天成交额）', ''
                t0 = time.time()
                rc = run_thetadl(name, args, skip, 0, 0.0, st, cmd=[sys.executable, '-B', str(POOL)])
                st.complete = False
                if st.stop.is_set():
                    st.batches[name][2] = '待续（本轮时间到）'
                elif rc == 0:
                    st.batches[name][0:3] = [1, 1, '完成']
                    msg = f'{name} B11 名单已排好，本轮收尾，下一轮按名单下载：用时 {hms(time.time() - t0)}'
                    print(msg, flush=True)
                    if report:
                        log_append(f'- {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] {msg}')
                else:
                    st.batches[name][2] = '失败'
                    st.error(f'{name} 排名单失败（返回码 {rc}），下一轮接着排')
                break
            dirs = {'/'.join(rel(j.path).split('/')[:2]) for j in jobs}
            datasets = {d.split('/', 1)[0] for d in dirs}
            with st.lock:
                st.current = name
                st.step, st.step_line = '', ''
            stalls, prev, t0, ran = 0, None, time.time(), False
            while not st.stop.is_set():
                try:
                    remote = remote_index(datasets)
                except RuntimeError as e:
                    st.error(f'{name} 列远端失败：{str(e)[-200:]}，{R.PAUSE}s 后重试')
                    time.sleep(R.PAUSE)
                    continue
                if datasets & hive.COMPACT and not hydrate({d for d in dirs if d.split('/', 1)[0] in hive.COMPACT},
                                                            remote, st):
                    st.batches[name][2] = '跳过（EOD/OI 拉回失败）'
                    st.complete = False
                    break
                by_dir = T.index_dirs(remote)
                left = [j for j in jobs if not _remote_done(j, by_dir) and not j.done()]
                base = len(jobs) - len(left)
                with st.lock:
                    st.batches[name][0], st.batches[name][2] = base, '下载中'
                if not left:
                    break
                skip.write_text('\n'.join(sorted(remote)), encoding='utf-8')
                ran = True
                rc = run_thetadl(name, args, skip, base, st.batches[name][3], st)
                if rc == 0 or st.stop.is_set():
                    break
                stalls = 0 if prev is None or len(left) < prev else stalls + 1
                prev = len(left)
                if stalls >= R.STALLS:
                    st.batches[name][2] = '失败'
                    st.complete = False
                    st.error(f'{name} 连续 {R.STALLS} 轮没有新完成的块，跳过本批（下一轮重试）')
                    break
                print(f'RETRY {name}：返回码 {rc}，{R.PAUSE}s 后重新登录再跑', flush=True)
                time.sleep(R.PAUSE)
            if st.stop.is_set():
                st.complete = False
                st.batches[name][2] = '待续（本轮时间到）'
                break
            if st.batches[name][2] == '下载中':
                st.batches[name][2] = '完成'
                if ran:                       # 远端早已齐全（如 EOD / OI 拉回后无事可做）不算本轮完成，不记
                    msg = f'{name} 下载完成：{st.batches[name][1]} 块，本轮用时 {hms(time.time() - t0)}'
                    print(msg, flush=True)
                    if report:
                        log_append(f'- {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] {msg}')
        else:
            dec_wait(rows, st, skip, report)
    finally:
        with st.lock:
            st.current = None
        st.dl_done.set()


DEC_EVERY, DEC_RETRY = 600, 1800      # 等新的一天时每 10 分钟看一次；补失败了隔 30 分钟再补
IDLE_REPAIR_BUDGET, IDLE_REPAIR_GAP = 900, 10    # 空档补漏：每遍最多 15 分钟；两遍之间只歇 10 秒（2026-12-25 用户要补完就接下一轮，原来歇 2 分钟）


def idle_repair(st: State, report: bool, budget_s: float = IDLE_REPAIR_BUDGET) -> int | None:
    """队列空着（等 12 月下一天）时跑一遍补漏（--repair-round：先整天缺失、再部分缺失），子进程、与下载串行，
    同一账户任何时候只有一个会话。本轮时间到就停（st.stop），返回码；出错只记不抛。"""
    cmd = [sys.executable, '-B', str(Path(__file__).resolve()), '--repair-round', str(int(budget_s)),
           *(['--report'] if report else [])]
    ref = os.environ.get('CODE_REF')
    if ref and not LOCAL:      # 2026-12-25：每遍补漏前拉一次分支最新代码，推上去的改动下一遍就用上，不用等下一轮队列
        try:
            root = R.IB2.parent
            f = subprocess.run(['git', '-C', str(root), 'fetch', '-q', '--depth=1', 'origin', ref], timeout=90,
                               capture_output=True, text=True)
            if f.returncode == 0:
                old = subprocess.run(['git', '-C', str(root), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip()
                subprocess.run(['git', '-C', str(root), 'reset', '-q', '--hard', 'FETCH_HEAD'], timeout=60, check=True)
                new = subprocess.run(['git', '-C', str(root), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip()
                if new != old:
                    print(f'REPAIR 代码更新 {old} → {new}', flush=True)
            else:
                print(f'REPAIR 拉最新代码失败（照旧用本地代码）：{f.stderr.strip()[:200]}', flush=True)
        except Exception as e:  # noqa: BLE001
            print(f'REPAIR 拉最新代码失败（照旧用本地代码）：{type(e).__name__}: {str(e)[:200]}', flush=True)
    try:
        p = subprocess.Popen(cmd, cwd=R.IB2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding='utf-8', errors='replace', bufsize=1, env={**os.environ, 'PYTHONUNBUFFERED': '1'})
    except OSError as e:
        st.error(f'空档补漏起不来：{e}')
        return None
    def watch():           # 本轮时间到就停这一遍（补漏自带内存保护，不交给下载的卡住 / 内存保护）
        while p.poll() is None:
            if st.stop.wait(2):
                p.terminate()
                return
    threading.Thread(target=watch, name='idle-repair-stop', daemon=True).start()
    for line in p.stdout:
        line = line.rstrip()
        if line and not line.startswith(('<!--', '###', '更新 ', '|')):
            print(f'REPAIR {line}', flush=True)
    rc = p.wait()
    with st.lock:
        st.repairs += 1
    if rc not in (0, None) and not st.stop.is_set():
        st.error(f'空档补漏这一遍返回码 {rc}，{IDLE_REPAIR_GAP}s 后再跑')
    return rc


def dec_wait(rows, st: State, skip: Path, report: bool, every: float = DEC_EVERY, retry: float = DEC_RETRY,
             clock=time.time, newest=None, repair: bool | None = None):
    """其它批都完成、只差 B15 时不收工（不写 ALL_DONE）：订阅 12 月底停、哪天停不知道，所以每过完一天就补一天，
    直到 12-31 下进来，或 dec.py 探到 ThetaData 明确拒绝访问记了 ended（manifest.b15 变空）。
    等的时候不起子进程、不占 ThetaData 会话；本轮时间到就留给下一轮（下一轮开头先跑一次 B15，再接着等）。"""
    newest = newest or T.ready_day          # 与 dec.py 同一判据：美东凌晨 4 点后才算前一个交易日已出
    repair = (not LOCAL) if repair is None else repair
    names = [n for n, _, a in rows if a[:1] == [M.DEC_STEP]]
    if not names or any(v[2] != '完成' for n, v in st.batches.items() if n not in names):
        return
    name, last = names[0], DEC_LAST_DAY
    next_try = 0.0
    while True:
        if not M.b15():
            st.batches[name][0:3] = [1, 1, '完成']
            return
        through = M.dec_through()
        due = through is None or date.fromisoformat(through) < min(newest(), last)
        if due and clock() >= next_try:
            with st.lock:
                st.current = name
                st.batches[name][2] = '下载中'
            rc = run_thetadl(name, [M.DEC_STEP], skip, 0, 0.0, st, cmd=[sys.executable, '-B', str(DEC)])
            with st.lock:
                st.current = None
            if st.stop.is_set():
                break
            if rc == 0:
                msg = f'{name} 补 12 月：{dec_summary()}'
                print(msg, flush=True)
                if report:
                    log_append(f'- {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] {msg}')
            else:
                next_try = clock() + retry
                st.error(f'{name} 补 12 月失败（返回码 {rc}），{retry / 60:.0f} 分钟后再补')
            continue
        st.batches[name][2] = ('等 12 月下一天' if not due else '补失败，稍后再补') + '（空档补漏中）'
        if st.stop.is_set():
            break
        if repair:      # 2026-12-19 用户要：没下载的时候不间断地重跑补漏；每遍完歇 IDLE_REPAIR_GAP 秒再看要不要补 12 月
            left = st.budget_s - (time.time() - st.t0) - 120
            idle_repair(st, report, budget_s=max(60.0, min(IDLE_REPAIR_BUDGET, left)))
            if st.stop.is_set() or st.stop.wait(IDLE_REPAIR_GAP):
                break
        elif st.stop.wait(every):
            break
    st.complete = False
    st.batches[name][2] = '待续（本轮时间到）'


# ------------------------------------------------------------------ 上传线程

def upload_pass(known: dict, st: State) -> bool:
    """一次同步 + 核对 + 释放。返回是否还有没核对上的文件。"""
    files = scan()
    stale = drop_local_superseded(files)
    pending = {k: v for k, v in files.items() if known.get(k) != v and k not in stale}
    if not pending:
        return False
    # 两阶段登记：同步前先登记意向（路径、无哈希），核对后再登记哈希。取消正好卡在「已上传、未登记哈希」之间时，
    # 重压作业见到只有意向、远端已有的文件，会补登记当前哈希再重压——不会有 zstd 3 文件漏在登记外（2026-12-01 加固）。
    # 意向没登记上就整轮不同步（R.sync 同步整个数据根，没法只排除某几个文件），下一轮再试。
    if ZSTD != 19:
        new = sorted(k for k in pending if R.is_intraday(k) and k.endswith('.parquet') and k not in INTENTS)
        if new:
            if not register(new, st, intent=True):
                return True
            INTENTS.update(new)
    try:
        remote = push(pending)
    except Exception as e:  # noqa: BLE001
        with st.lock:
            st.sync_fail += 1
        st.error(f'同步失败：{type(e).__name__} {str(e)[-200:]}')
        return True
    ok = {}
    for k, v in pending.items():
        p = R.ROOT / k
        if remote.get(k) == v and p.exists() and p.stat().st_size == v:
            ok[k] = v
    compact = {k.rsplit('/', 1)[0] for k in ok if k.split('/', 1)[0] in hive.COMPACT}
    if compact:     # 删被盖住的旧区间文件要看同目录的远端：只列这几个目录（EOD / OI 的目录都很小）
        try:
            prune_superseded(ok, {**remote_index(compact), **remote}, st)
        except RuntimeError as e:
            st.error(f'列 EOD / OI 目录失败（被盖住的旧文件下次再删）：{str(e)[-160:]}')
    low = [k for k in ok if R.is_intraday(k) and k.endswith('.parquet')] if ZSTD != 19 else []
    if low and not register(low, st):
        ok = {k: v for k, v in ok.items() if k not in low}     # 没登记上就先不删、不算核对完，下一轮再登记
    for k, v in ok.items():
        known[k] = v
        with st.lock:
            st.up_files += 1
            st.up_bytes += v
        if R.is_intraday(k) and k.endswith('.parquet'):
            (R.ROOT / k).unlink()
            with st.lock:
                st.freed += 1
                st.freed_bytes += v
    left = len(pending) - len(ok)
    with st.lock:
        st.syncs += 1
        st.last_sync = time.time()
    return left > 0


def push(pending: dict) -> dict[str, int]:
    """按需上传（2026-12-18 起替代整库 hf buckets sync，见 run.py 的 429 说明）：只查 pending 这些路径的远端现状，
    远端没有、大小不同或本地更新（与 hf sync 同一判据：mtime 晚 1 秒以上）的才传，一次批量上传，再只查这些路径核对。
    整个过程 API 次数 ≈ 2 次 paths-info（每 1000 个路径一次）+ 1 个 xet 写令牌 + 1 次 /batch，与 bucket 有多少文件无关。
    返回 pending 里远端现在有的：相对路径 → 字节（顺带把 xet_hash 记进 HASHES）。"""
    head = f'{R.REMOTE}/'
    keys = sorted(pending)
    before = R.paths_info(head + k for k in keys)
    send = []
    for k in keys:
        p = R.ROOT / k
        try:
            size, mtime = p.stat().st_size, p.stat().st_mtime
        except OSError:
            continue
        r = before.get(head + k)
        if r is None or r[0] != size or mtime - r[2] > 1:
            send.append((p, head + k))
    R.upload(send)
    after = R.paths_info(head + k for k in keys) if send else before
    out = {}
    for path, (size, h, _) in after.items():
        out[path[len(head):]] = size
        HASHES[path[len(head):]] = h
    return out


def _bucket_api():
    return R.api()          # 套了限流重试的 HfApi（run.RetryApi）


def _covers(s, t) -> bool:
    """区间 s 是否完全盖住同目录的 t（hive.span 的结果）：同规格、s 的月份区间包含 t 且不相同；.nodata 不盖有数据的。"""
    return t[0] == s[0] and s[1] <= t[1] and t[2] <= s[2] and (t[1], t[2]) != (s[1], s[2]) and (t[3] or not s[3])


def drop_local_superseded(keys) -> set[str]:
    """本地 EOD / OI 目录里被同目录另一个文件完全盖住的旧文件，直接在本地删掉，返回删掉的相对路径。

    12-18 查明：远端旧月文件删了又回来，是因为拉回（hydrate）把远端的年文件和旧月文件一起拉到本地，
    上传线程先核对上年文件、删了远端旧月文件，下一遍再扫到本地还留着的旧月文件，远端「没有」就又传了上去
    （服务器上传时间全部晚于年文件，7,177 个无一例外）。本地先删掉被盖住的，它们就永远不会进待传。"""
    by_dir = defaultdict(list)
    for k in keys:
        if k.split('/', 1)[0] in hive.COMPACT and '/' in k:
            d, name = k.rsplit('/', 1)
            sp = hive.span(name)
            if sp:
                by_dir[d].append((k, sp))
    gone = set()
    for items in by_dir.values():
        for k, t in items:
            if any(o != k and _covers(s, t) for o, s in items):
                gone.add(k)
    for k in gone:
        (R.ROOT / k).unlink(missing_ok=True)
    return gone


def prune_superseded(ok: dict, remote: dict, st: State) -> list[str]:
    """EOD / OI（hive.COMPACT）：刚核对上远端的区间文件，把远端同目录、同规格、区间被它完全盖住的旧文件一次删掉。
    同步只增不删：B7 把 2026-11 并进 2026 年文件后，远端会同时有 _202601-202610 与 _202601-202611（还可能有合并前
    传上去的 _202611 月文件），1–10 月读两遍。新文件是 hive.compact 在本机从拉回的旧文件逐月核对后拼的，所以被盖住的
    就是它的子集。2026-12-08 用户同意删（#10）。.nodata 不拿来删有数据的文件。失败记告警、不抛，下一次核对上时再删。"""
    gone = set()
    for k in ok:
        if k.split('/', 1)[0] not in hive.COMPACT:
            continue
        d, name = k.rsplit('/', 1)
        s = hive.span(name)
        if not s:
            continue
        for r in remote:
            rd, rn = r.rsplit('/', 1)
            t = hive.span(rn) if rd == d and r != k else None
            if t and _covers(s, t):
                gone.add(r)
    if not gone:
        return []
    gone = sorted(gone)
    try:
        _bucket_api().batch_bucket_files(R.BUCKET, delete=[f'{R.REMOTE}/{r}' for r in gone])
    except Exception as e:  # noqa: BLE001  不挡上传；告警进状态评论，下一次核对上时再删
        st.error(f'删除被覆盖的旧文件失败（{len(gone)} 个，下次再删）：{type(e).__name__}: {str(e)[:160]}')
        return []
    for r in gone:
        remote.pop(r, None)
    msg = f'删掉被覆盖的旧文件 {len(gone)} 个：' + '，'.join(r.rsplit('/', 1)[1] for r in gone[:6]) \
        + (f' …另 {len(gone) - 6} 个' if len(gone) > 6 else '')
    print(msg, flush=True)
    if REPORT:
        try:
            log_append(f'- {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] {msg}')
        except Exception as e:  # noqa: BLE001  评论发不出去不影响删除结果
            st.error(f'删除记录发评论失败：{str(e)[:160]}')
    return gone


def register(rels, st: State, intent: bool = False) -> bool:
    """追加登记到 bucket 的 META（只增，一次一个小文件）。intent=False：刚核对上的 zstd 3 盘中月文件，每行「路径 TAB
    远端 xet_hash」；intent=True：即将同步的文件，每行「路径 TAB」（哈希留空 = 将以 zstd 3 上传，见 upload_pass）。"""
    tmp = R.IB2 / 'temp' / 'zstd3.tsv'
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(''.join(f'{k}\t{"" if intent else HASHES.get(k, "")}\n' for k in sorted(rels)), encoding='utf-8')
    name = f"{os.environ.get('GITHUB_RUN_ID', 'local')}-{time.time_ns()}{'-intent' if intent else ''}.tsv"
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', str(tmp), f'hf://buckets/{R.BUCKET}/{META}/{name}'])
        return True
    except RuntimeError as e:
        st.error(f'登记 zstd3 {"意向失败（本轮不同步）" if intent else "清单失败（先不删本地）"}：{str(e)[-200:]}')
        return False


def uploader(st: State):
    known: dict[str, int] = {}
    tries, parts_at = 0, time.time()
    while True:
        finished = st.dl_done.wait(SYNC_EVERY)
        left = upload_pass(known, st)
        if not LOCAL and not finished and time.time() - parts_at >= PARTS_EVERY:   # 本机盘留着，日分片不用推
            checkpoint_parts(st)
            parts_at = time.time()
        if finished:
            tries += 1
            if not left or tries >= 5:
                if left:
                    st.error('收尾时仍有文件没核对上（留在本轮机器上，下一轮会重下这些块）')
                break


# ------------------------------------------------------------------ 监控与外部观察窗口

def cpu() -> tuple[int, int]:
    """/proc/stat 的总 jiffies 与空闲 jiffies（两次相减得 CPU 占用）；没有 /proc（Windows）用 psutil 的累计秒数。"""
    try:
        v = [int(x) for x in Path('/proc/stat').read_text().split('\n', 1)[0].split()[1:]]
        return sum(v), v[3] + v[4]
    except (OSError, ValueError, IndexError):
        if psutil is None:
            return 0, 0
        t = psutil.cpu_times()
        return int(sum(t) * 100), int(t.idle * 100)


def backlog() -> tuple[int, float]:
    """还在 .parts 里、没写成月文件的块数与大小（GB）：同时在下几块就是几块（盘中端点逐日落分片，整月下完才写月文件），
    写盘跟不上时也会涨。"""
    n, b = 0, 0
    for top, dirs, _ in os.walk(R.ROOT):
        if top.endswith('.parts'):
            n += 1
            b += sum(os.path.getsize(os.path.join(t, f)) for t, _, fs in os.walk(top) for f in fs)
            dirs[:] = []
    return n, b / 1e9


def net() -> tuple[int, int]:
    try:
        rx = tx = 0
        for line in Path('/proc/net/dev').read_text().splitlines()[2:]:
            name, data = line.split(':', 1)
            if name.strip() != 'lo':
                f = data.split()
                rx, tx = rx + int(f[0]), tx + int(f[8])
        return rx, tx
    except OSError:
        if psutil is None:
            return 0, 0
        c = psutil.net_io_counters()
        return c.bytes_recv, c.bytes_sent


def mem_gb() -> tuple[float, float] | None:
    """(可用, 总) 内存 GB：Linux 读 /proc/meminfo 的 MemAvailable，别处用 psutil；都没有返回 None。"""
    try:
        kv = {k: int(v.split()[0]) for k, v in (ln.split(':', 1) for ln in Path('/proc/meminfo').read_text().splitlines())}
        return kv['MemAvailable'] / 1e6, kv['MemTotal'] / 1e6
    except (OSError, ValueError, KeyError, IndexError):
        if psutil is None:
            return None
        v = psutil.virtual_memory()
        return v.available / 1e9, v.total / 1e9


def mem() -> str:
    """状态行里的内存读数：runner 被饿死（"lost communication"）时日志全丢，状态评论里留最后一次读数。"""
    m = mem_gb()
    return f'内存可用 {m[0]:.1f}/{m[1]:.0f} GB' if m else '内存 —'


def procs() -> list[tuple[int, int, str, float]]:
    """(pid, ppid, 标签, RSS GB)：读 /proc（只 Linux；别处返回空）。标签按命令行认 thetadl / cloud / hf，其余用进程名。"""
    out = []
    for d in Path('/proc').glob('[0-9]*'):
        try:
            kv = dict(ln.split(':', 1) for ln in (d / 'status').read_text().splitlines() if ':' in ln)
            argv = (d / 'cmdline').read_bytes().split(b'\0')
        except (OSError, ValueError):
            continue
        rss = int(kv.get('VmRSS', '0 kB').split()[0]) / 1e6
        cmd = b' '.join(argv)
        label = ('thetadl' if b'thetadl.py' in cmd else 'cloud' if b'cloud.py' in cmd
                 else 'hf' if b'hf' in argv or b'buckets' in argv else kv.get('Name', '?').strip())
        out.append((int(d.name), int(kv.get('PPid', '0').strip() or 0), label, rss))
    return out


def hogs(rows, root: int | None = None) -> dict[str, float]:
    """按标签合计 RSS（GB）；root 的子孙进程算进 thetadl（SDK 若起子进程也归它）。"""
    kids, tree = {}, set()
    for pid, ppid, _, _ in rows:
        kids.setdefault(ppid, []).append(pid)
    stack = [root] if root else []
    while stack:
        x = stack.pop()
        tree.add(x)
        stack += kids.get(x, [])
    g: dict[str, float] = {}
    for pid, _, label, rss in rows:
        key = 'thetadl' if pid in tree else label
        g[key] = g.get(key, 0.0) + rss
    return g


def hogs_text(g: dict[str, float], n: int = 3) -> str:
    return ' · '.join(f'{k} {v:.1f}G' for k, v in sorted(g.items(), key=lambda kv: -kv[1])[:n])


def guard(st: State, every: float = GUARD_EVERY):
    """内存 / 卡住保护：见文件头。只在磁盘保护没有暂停子进程时判；暂停期间不算卡住。
    内存低时只有下载子进程（含子孙）是最大的内存户才重启它：2026-12-02 第一版不看是谁占的，28 分钟连杀 9 次、
    每次一过 60 秒宽限内存又低，说明大户在别处，杀下载只会拖慢。别人占着时只记一条（每 5 分钟最多一条）。"""
    told = 0.0
    while not st.dl_done.wait(every):
        now, m = time.time(), mem_gb()
        low = bool(m and m[0] < MEM_LOW_GB)
        p0 = st.proc
        g = hogs(procs(), p0.pid if p0 else None) if low else {}
        why = tell = None
        with st.lock:
            p = st.proc
            if p is None or p.poll() is not None:
                continue
            if st.paused:
                st.proc_last = now
                continue
            if low and now - st.proc_t0 > 60:   # 刚重启的给 60 秒
                if not g or max(g, key=g.get) == 'thetadl':
                    why = f'可用内存 {m[0]:.1f} GB < {MEM_LOW_GB} GB（{hogs_text(g) or "无进程明细"}）'
                    st.restarts['内存'] += 1
                elif now - told > 300:
                    told = now
                    tell = f'可用内存 {m[0]:.1f} GB，但最大的不是下载子进程：{hogs_text(g)}；不重启'
            if why is None and now - st.proc_last > STALL_S:
                why = f'{int(now - st.proc_last)}s 没有输出'
                st.restarts['卡住'] += 1
        if tell:
            st.error(tell)
        if why is None:
            continue
        st.error(f'{st.current} 下载子进程{why}：重启（日分片在盘上，只丢在途几天）')
        p.terminate()
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()

def eta(st: State) -> tuple[str, str]:
    """本批与全部的剩余时间：按本轮下载的块数 / 估算字节外推（thetadl 估算偏多，但同类块之间比例稳定，粗估）。"""
    with st.lock:
        b = st.batches.get(st.current) if st.current else None
        secs, blocks, est = st.dl_seconds + (time.time() - st.proc_t0 if st.proc else 0), st.run_blocks, st.run_est
        left_est = sum((v[1] - v[0]) * v[3] for v in st.batches.values() if v[2] not in ('完成', '参数错误'))
    if not blocks or not secs:
        return '—', '—'
    batch = hms((b[1] - b[0]) * secs / blocks) if b else '—'
    total = hms(left_est * secs / est) if est else '—'
    return batch, total


def render(st: State, rx: float, tx: float, free_gb: float, local_gb: float) -> tuple[str, str]:
    batch_eta, total_eta = eta(st)
    with st.lock:
        b = st.batches.get(st.current) if st.current else None
        done = sum(v[0] for v in st.batches.values())
        total = sum(v[1] for v in st.batches.values())
        cur = (f'{st.current} {bar(b[0], b[1])} {b[0]}/{b[1]} 块 {100 * b[0] / max(1, b[1]):.0f}%'
               if b else ('收尾中' if st.dl_done.is_set() else '准备中'))
        if b and st.step:       # 占位批算 1 块，进度看它自己的输出
            cur = f'{st.current} {st.step}：{st.step_line or "启动中"}'
        last = f'{int(time.time() - st.last_sync)}s 前' if st.last_sync else '—'
        saved = f'{int(time.time() - st.parts_saved)}s 前' if st.parts_saved else '—'
        line = (f'[{datetime.now(BJ):%H:%M}] {cur} | ↓{rx:.1f} ↑{tx:.1f} MB/s | 本地 {local_gb:.1f} GB 盘余 {free_gb:.0f} GB {mem()}'
                f'{" 已暂停" if st.paused else ""} | 已传 {st.up_files} 件 {st.up_bytes / 1e9:.2f} GB 释放 {st.freed}'
                f' | {st.diag} | 本批 ETA {batch_eta} | 总 {done}/{total} 块 ETA {total_eta} | 运行 {hms(time.time() - st.t0)}')
        run = os.environ.get('GITHUB_RUN_ID')
        url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{run}"
        who = f'run [{run}]({url})' if run else f'本机 {platform.node()}'
        rows = '\n'.join(f'| {n} | `{bar(v[0], v[1], 12)}` | {v[0]}/{v[1]} | {v[2]} |' for n, v in st.batches.items())
        errs = '\n'.join(f'- {e}' for e in st.errors) or '- 无'
        md = (f'{MARK}\n### ThetaData 下载队列（{src()}） · 实时状态（每 {TICK}s 更新）\n'
              f'更新 {datetime.now(BJ):%Y-%m-%d %H:%M}（北京） · {who} · 本轮已跑 {hms(time.time() - st.t0)}'
              f' / 预算 {hms(st.budget_s)}\n\n'
              f'**当前** {cur} · 本批 ETA {batch_eta}\n\n'
              f'↓ {rx:.1f} MB/s · ↑ {tx:.1f} MB/s（近 1 分钟） · 本地 {local_gb:.1f} GB · 盘余 {free_gb:.0f} GB · {mem()}'
              f'{" · **下载已暂停（等上传释放）**" if st.paused else ""}\n\n'
              f'诊断：{st.diag} · 最近块：{" ／ ".join(st.recent) or "—"}\n\n'
              f'SDK：{st.sdk or "—"}\n\n'
              f'本轮已传 {st.up_files} 个文件 {st.up_bytes / 1e9:.2f} GB · 已释放 {st.freed} 个 {st.freed_bytes / 1e9:.2f} GB'
              f' · 同步 {st.syncs} 次 失败 {st.sync_fail} · 最近上传 {last}（只在有新写成的文件时刷新）'
              f' · 日分片已存 {saved}（每 {PARTS_EVERY}s 推到 bucket {PARTS}，中断后下一轮续下）\n\n'
              f'**总体** `{bar(done, total)}` {done}/{total} 块 · 剩余 ETA {total_eta}（按本轮速度与 thetadl 估算外推，粗估）\n\n'
              f'| 批 | 进度 | 块 | 状态 |\n|---|---|---|---|\n{rows}\n\n**最近告警**\n{errs}\n')
    return line, md


def gh(*args, body: str | None = None) -> str:
    if not shutil.which('gh') or not os.environ.get('GITHUB_REPOSITORY'):
        return ''
    inp = json.dumps({'body': body}) if body is not None else None
    done = subprocess.run(['gh', 'api', *args, *(['--input', '-'] if inp else [])], input=inp, capture_output=True,
                          text=True, encoding='utf-8', timeout=60)
    if done.returncode:
        print(f'WARN gh api {args[:2]} 失败：{done.stderr.strip()[-200:]}', flush=True)
        return ''
    return done.stdout.strip()


def comment_new(body: str) -> str:
    out = gh(f"repos/{os.environ.get('GITHUB_REPOSITORY')}/issues/{R.ISSUE}/comments", body=body)
    return str(json.loads(out)['id']) if out else ''


def log_append(section: str, mark: str = LOG_MARK,
               title: str = 'ThetaData 下载队列 · 记录（批次完成、测速结果追加在这里，不另发评论）',
               replace: bool = False) -> None:
    """把一段记录追加到 issue #10 上带 mark 的那条记录评论（没有就新建）；超过 LOG_LIMIT 从最早的内容截掉。
    replace=True 时不追加，整条覆盖成这一段（theta-repair 每轮记录：只留最近一轮，2026-12-12 起）。"""
    repo = os.environ.get('GITHUB_REPOSITORY')
    ids = gh(f'repos/{repo}/issues/{R.ISSUE}/comments', '--paginate', '--jq',
             f'.[] | select(.body | startswith("{mark}")) | .id').split()
    head = f'{mark}\n### {title}\n\n'
    if not ids:
        comment_new(head + section)
        return
    if replace:
        gh('-X', 'PATCH', f'repos/{repo}/issues/comments/{ids[-1]}', body=(head + section)[:LOG_LIMIT])
        return
    old = gh(f'repos/{repo}/issues/comments/{ids[-1]}', '--jq', '.body')
    rest = (old[len(head):] if old.startswith(head) else old.split('\n', 1)[-1]).strip()
    rest = (rest + '\n\n' + section if rest else section)[-(LOG_LIMIT - len(head)):]
    gh('-X', 'PATCH', f'repos/{repo}/issues/comments/{ids[-1]}', body=head + rest)


def status_comment(mark: str = MARK) -> str:
    """issue #10 上带 mark 的那条状态评论（没有就新建），以后每分钟原地改它。"""
    repo = os.environ.get('GITHUB_REPOSITORY')
    out = gh(f'repos/{repo}/issues/{R.ISSUE}/comments', '--paginate', '--jq',
             f'.[] | select(.body | startswith("{mark}")) | .id')
    ids = out.split()
    return ids[-1] if ids else comment_new(f'{mark}\n（启动中）')


def suspend(p, on: bool) -> bool:
    """暂停 / 继续下载子进程：POSIX 用 SIGSTOP / SIGCONT，Windows 用 psutil（NtSuspendProcess）。返回是否做成。"""
    try:
        if hasattr(signal, 'SIGSTOP'):
            p.send_signal(signal.SIGSTOP if on else signal.SIGCONT)
        elif psutil is not None:
            proc = psutil.Process(p.pid)
            proc.suspend() if on else proc.resume()
        else:
            return False
        return True
    except Exception as e:  # noqa: BLE001  OSError、psutil.NoSuchProcess / AccessDenied：子进程刚退出或没权限
        print(f'WARN {"暂停" if on else "继续"}下载子进程失败：{e}', flush=True)
        return False


def monitor(st: State, report: bool):
    cid = status_comment() if report else ''
    prev, prev_t, prev_cpu = net(), time.time(), cpu()
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    md = ''
    while not st.all_done.wait(TICK):
        cur, now = net(), time.time()
        dt = max(1e-6, now - prev_t)
        rx, tx = (cur[0] - prev[0]) / dt / 1e6, (cur[1] - prev[1]) / dt / 1e6
        prev, prev_t = cur, now
        free = shutil.disk_usage(R.ROOT if R.ROOT.exists() else R.IB2).free / 1e9
        local = sum(scan().values()) / 1e9 if R.ROOT.exists() else 0.0
        c = cpu()
        busy = 100 * (1 - (c[1] - prev_cpu[1]) / max(1, c[0] - prev_cpu[0]))
        prev_cpu = c
        nb, gb = backlog() if R.ROOT.exists() else (0, 0.0)
        with st.lock:
            again = ' · '.join(f'{k}重启 {v} 次' for k, v in st.restarts.items() if v)
            top = hogs_text(hogs(procs(), st.proc.pid if st.proc else None))
            st.diag = (f'CPU {busy:.0f}% / {os.cpu_count()} 核 · 在下 {nb} 块（日分片 {gb:.1f} GB）' + (f' · {again}' if again else '')
                       + (f' · 内存大户 {top}' if top else ''))
        with st.lock:
            p = st.proc
            if p:
                if not st.paused and free < PAUSE_GB:
                    st.paused = suspend(p, True)
                elif st.paused and free > RESUME_GB:
                    st.paused = not suspend(p, False)
            if not st.stop.is_set() and now - st.t0 > st.budget_s:
                st.stop.set()
                if p:
                    if st.paused:
                        suspend(p, False)
                        st.paused = False
                    p.terminate()
        if st.stop.is_set() and not st.dl_done.is_set():
            print('时间预算到：停下载，做最后一次同步核对', flush=True)
        line, md = render(st, rx, tx, free, local)
        print(line, flush=True)
        if cid:
            gh('-X', 'PATCH', f"repos/{os.environ.get('GITHUB_REPOSITORY')}/issues/comments/{cid}", body=md)
    if summary and md:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(md.replace(MARK, '') + '\n')


# ------------------------------------------------------------------ 主流程

def _hf_lib():
    """runner 的 venv 只装了下载依赖（hf 平时走 uvx），repair 要 HfApi：缺就装。"""
    try:
        import huggingface_hub  # noqa: F401
    except ImportError:
        subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, 'huggingface_hub'], check=True)


def repair_sweep(report: bool, budget_s: float = 300):
    """每轮开跑前插空补一次整天缺失（repair.sweep：先探测、有数据才修；服务端仍无数据时约十几秒）。
    在 thetadl 子进程登录之前做完：之后子进程的新会话会顶掉这里的会话，这里不再用它。任何异常不挡本轮下载，但和出错明细一样
    发到 issue 记录评论（2026-12-08 起：以前只打在 Actions 日志里，请求出错也被当成"服务端仍无数据"）。
    有新补、远端移出或任何出错才发；全是服务端无数据（正常）不发。"""
    stamp = f'[{datetime.now(BJ):%m-%d %H:%M}] 插空补整天缺失'
    try:
        _hf_lib()
        import repair
        try:   # 一次性只读核实剩余缺口（2026-12-17，结果存 bucket，存过就跳过）；出错不挡本轮
            import verify_gaps
            v = verify_gaps.once(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True))
            if v and report:
                log_append(f"[{datetime.now(BJ):%m-%d %H:%M}] 补漏剩余缺口核实：整天 "
                           + '，'.join(f'{k} {n}' for k, n in v['days'].items()) + '；部分 '
                           + '，'.join(f'{k} {n}' for k, n in v['parts'].items()))
        except Exception as e:  # noqa: BLE001
            print(f'VERIFY 出错（不影响本轮）{type(e).__name__}: {str(e)[:200]}', flush=True)
        res = repair.sweep(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True), budget_s=budget_s)
    except Exception as e:  # noqa: BLE001  不挡下载，但要让人看见
        msg = f'{type(e).__name__}: {str(e)[:200]}'
        print(f'WARN 插空补缺失出错（不影响本轮）：{msg}', flush=True)
        if report:
            log_append(f'{stamp}：整体出错（本轮没补，不影响下载）：{msg}')
        return
    fixed = [r for r in res['out'] if r.get('status') == '已补并上传']
    errs = [*(f'探测 {s}' for s in res['probe_err']), *(f'文件尾 {s}' for s in res['tail_err']),
            *(f'修复 {s}' for s in res['fix_err']), *([f"清单写回 {res['save_err']}"] if res['save_err'] else [])]
    g = res.get('gaps') or {}
    if report and (g.get('fixed') or g.get('err')):
        log_append(f"{stamp.replace('整天缺失', '部分缺失（逐合约）')}：{g.get('files', 0)} 个文件，补上 {g.get('fixed', 0)} 个合约·日，"
                   f"清单还剩 {g.get('left')}，出错 {len(g.get('err') or [])}"
                   + ''.join(f'\n  - {s}' for s in (g.get('err') or [])[:5]))
    if report and (fixed or res['done'] or errs or res['skipped']):
        log_append(f'{stamp}：新补 {len(fixed)} 个'
                   + ('（' + '，'.join(r['rel'].rsplit('/', 1)[1] for r in fixed[:10]) + '）' if fixed else '')
                   + f"，远端已补好移出 {res['done']} 个，服务端仍无数据 {res['nodata']}，探测出错 {len(res['probe_err'])}，"
                   f"文件尾读不出 {len(res['tail_err'])}，修复出错 {len(res['fix_err'])}，超时没探测或没修 {res['skipped']}，"
                   f"还剩 {res['left']} 个"
                   + (''.join(f'\n  - {s}' for s in errs[:5]) + (f'\n  - …另 {len(errs) - 5} 条见 Actions 日志' if len(errs) > 5 else '')
                      if errs else ''))


def repair_md(p: dict, res: dict | None = None) -> str:
    """theta-repair 状态评论：当前阶段、进度条、正在处理的、已补、两张清单还剩多少、最近日志。"""
    run = os.environ.get('GITHUB_RUN_ID')
    url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{run}"
    who = f'run [{run}]({url})' if run else f'本机 {platform.node()}'
    now = time.time()
    t0, budget = p.get('round_t0', now), p.get('round_budget', 0)
    done, total = p.get('done', 0), p.get('total', 0)
    d = p.get('days_res')
    days = (f"整天缺失：新补 {d['new']}，远端已补好移出 {d['done']}，服务端仍无数据 {d['nodata']}，超时没探 {d['skipped']}，"
            f"出错 {d['err']}" + (f"，多次中断跳过 {d['crashed']}" if d.get('crashed') else '')
            + f"，清单还剩 **{d['left']}**" if d else '整天缺失：进行中')
    g = (res or {}).get('gaps')
    gaps = (f"部分缺失：处理 {g['files']} 个文件，补上 {g['fixed']} 个合约·日，出错 {len(g['err'])}，清单还剩 **{g['left']}**"
            if g else ('部分缺失：进行中，已补 ' + str(p.get('fixed', 0)) + ' 个合约·日' if p.get('phase') == '部分缺失'
                       else '部分缺失：未开始'))
    phase = p.get('phase', '准备中')
    cur = (f"**{phase}** · {p.get('step', '')} `{bar(done, total)}` {done}/{total}" if phase not in ('完成', '准备中')
           else f'**{phase}**')
    recent = '\n'.join(f'    {s}' for s in p.get('recent', [])) or '    —'
    return (f'{REPAIR_MARK}\n### theta-repair 补缺 · 实时状态（每 {TICK}s 更新；每轮完成立即接力）\n'
            f'更新 {datetime.now(BJ):%Y-%m-%d %H:%M}（北京） · {who} · 本轮已跑 {hms(now - t0)} / 预算 {hms(budget)} · {mem()}\n\n'
            f'{cur}' + (f" · 正在：{p['current']}" if p.get('current') else '') + '\n\n'
            f'- {days}\n- {gaps}\n\n最近日志：\n\n{recent}\n')


REPAIR_MEM_FLOOR_GB = 1.0   # theta-repair 可用内存低于它就自己退出：进程先死比整台 runner 被饿死好（后者整轮挂着占锁约半小时）


def repair_mem_guard(stop: threading.Event, on_low, floor: float = REPAIR_MEM_FLOOR_GB, every: float = 1.0, probe=None):
    """每秒看一次可用内存，低于 floor 调 on_low(可用 GB) 一次后返回。2026-12-11：theta-repair 连着十几轮都在修同一个
    1 秒报价大月文件时 runner 收到 shutdown signal，job 收不了尾，接力链每轮白等约 30 分钟。"""
    probe = probe or mem_gb
    while not stop.wait(every):
        m = probe()
        if m and m[0] < floor:
            on_low(m[0])
            return


DIAG_LOG_MARK = '<!-- theta-repair-diag -->'
OFFICIAL_LOG_MARK = '<!-- theta-repair-official -->'
PHASEP_LOG_MARK = '<!-- theta-repair-phase-p -->'


def repair_round(report: bool, budget_s: float) -> int:
    """theta-repair 工作流的一轮：repair.sweep（整天 → 部分缺失），同时像下载队列一样每 TICK 秒原地更新 issue #10 的状态评论，
    结束时往 theta-repair 记录评论追加一行本轮小结；left / fixed 写进 GITHUB_OUTPUT（left=0 时工作流自停）。"""
    _hf_lib()
    import repair
    repo = os.environ.get('GITHUB_REPOSITORY')
    cid = status_comment(REPAIR_MARK) if report else ''
    stop = threading.Event()

    def push(md):
        if cid:
            gh('-X', 'PATCH', f'repos/{repo}/issues/comments/{cid}', body=md)

    def tick():
        while not stop.wait(TICK):
            md = repair_md(repair.progress())
            print(md.splitlines()[4], flush=True)
            push(md)
    th = threading.Thread(target=tick, name='repair-status', daemon=True)
    th.start()

    def low(gb):
        # 中断标记（bucket _meta/repair/inflight.json）已在修之前写好：下一轮会把这个目标排到最后，满 MAX_CRASH 次跳过
        print(f'ERROR 可用内存只剩 {gb:.1f} GB，主动退出本轮，免得整台 runner 被饿死', flush=True)
        try:
            push(repair_md(repair.progress()) + f'\n**本轮因内存不足主动退出**（可用 {gb:.1f} GB）；下一轮把正在修的目标排到最后。\n')
        except Exception:  # noqa: BLE001
            pass
        os._exit(137)
    threading.Thread(target=repair_mem_guard, args=(stop, low), name='repair-mem', daemon=True).start()
    push(repair_md(repair.progress()))
    stamp = f'[{datetime.now(BJ):%m-%d %H:%M}]'
    title = 'theta-repair 补缺 · 最近一轮记录（每轮覆盖这一条；实时进度见状态评论）'
    try:   # 一次性官方工具对照（2026-12-22 用户要用 ThetaData 官方的东西对照）：Terminal v3 与官方 Python 库，在登录 thetadatadx 之前
        import official_compare
        t_o = time.time()
        ores = official_compare.once(R.api(), log=lambda s: print(s, flush=True))
        if ores and report:
            log_append(ores['md'] + f"\n\n（用时 {ores['elapsed']}s；逐条原始返回在 bucket {official_compare.OFFICIAL_JSON}）",
                       OFFICIAL_LOG_MARK, '补漏缺口 · ThetaData 官方工具对照（只读）', replace=True)
        budget_s = max(60, budget_s - (time.time() - t_o))
    except Exception as e:  # noqa: BLE001
        print(f'OFFICIAL 出错 {type(e).__name__}: {str(e)[:300]}', flush=True)
    try:   # 第三批（2026-12-24 数据核查线程改过的清单）：要订阅的重新请求排在第二批前面；做完就不再跑
        import phase_p
        t_p = time.time()
        pres = phase_p.run(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True), deadline_s=3600)   # 12-25 加快：每轮多做
        if pres and pres.get('done') and report:
            log_append(pres['md'] + f"\n\n（用时 {pres['elapsed']}s；逐条结果在 bucket {phase_p.PROG}）",
                       PHASEP_LOG_MARK, '补漏缺口 · 第三批（只另存，不改官方文件）', replace=True)
        budget_s = max(60, budget_s - (time.time() - t_p))
    except Exception as e:  # noqa: BLE001  不影响本轮补缺
        print(f'PHASEP 出错 {type(e).__name__}: {str(e)[:300]}', flush=True)
    try:   # 一次性原始返回诊断（2026-12-22 用户要查根因）：只读；存过结果就跳过；用掉的时间从本轮预算里扣
        import diag_gaps
        t_d = time.time()
        dres = diag_gaps.once(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True),
                              deadline_s=1500)    # 诊断一次性，可以超过本遍补漏预算（队列这一轮有几个小时）
        if dres and report:
            log_append(dres['md'] + f"\n\n（用时 {dres['elapsed']}s；逐条原始结果在 bucket {diag_gaps.DIAG_JSON}）",
                       DIAG_LOG_MARK, '补漏缺口 · 原始返回诊断（只读）', replace=True)
        budget_s = max(60, budget_s - (time.time() - t_d))
    except Exception as e:  # noqa: BLE001  诊断失败不影响本轮补缺
        print(f'DIAG 出错 {type(e).__name__}: {str(e)[:300]}', flush=True)
    try:   # 部分缺失补登记（2026-12-24）：gaps.json 只在 12-10 建过一次，之后新文件的 .gaps.json 没人登记；每 6 小时全量对一遍
        import gaps_n
        from datetime import datetime as _dt
        meta = gaps_n._jload(R.api(), gaps_n.REG_META, {})
        last = _dt.fromisoformat(meta['at']).timestamp() if meta.get('at') else 0
        if time.time() - last > 6 * 3600:
            t_g = time.time()
            gaps_n.register(R.api(), log=lambda s: print(s, flush=True))
            budget_s = max(60, budget_s - (time.time() - t_g))
    except Exception as e:  # noqa: BLE001  补登记失败不影响本轮补缺
        print(f'GAPSN 补登记出错 {type(e).__name__}: {str(e)[:300]}', flush=True)
    try:   # 12 月每天新补的 1 分钟短块（2026-12-24）：查合约行在、bid / ask 整天为 0 的，有就重新请求、逐笔还原另存；排在 B15 补完之后
        import phase_o
        t_z = time.time()
        phase_o.dec_zero(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True), deadline_s=900)
        budget_s = max(60, budget_s - (time.time() - t_z))
    except Exception as e:  # noqa: BLE001  不影响本轮补缺
        print(f'DECZERO 出错 {type(e).__name__}: {str(e)[:300]}', flush=True)
    if os.environ.get('REPAIR_VERIFY') == '1':
        # 一次性核实（2026-12-17）：先问 ThetaData 剩下的缺口为什么拿不到，只读；用掉的时间从本轮预算里扣
        import verify_gaps
        t_v = time.time()
        try:
            verify_gaps.run(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True),
                            deadline_s=min(420, budget_s * 0.6))
        except Exception as e:  # noqa: BLE001  核实失败不影响本轮补缺
            print(f'VERIFY 出错 {type(e).__name__}: {str(e)[:200]}', flush=True)
        budget_s = max(60, budget_s - (time.time() - t_v))
    try:
        res = repair.sweep(R.api(), T.make_client('standard'), log=lambda s: print(s, flush=True), budget_s=budget_s)
    except Exception as e:  # noqa: BLE001  整轮出错：状态评论与记录都写明，再抛给工作流（本步失败可见）
        stop.set()
        msg = f'{type(e).__name__}: {str(e)[:300]}'
        push(repair_md(repair.progress()) + f'\n**本轮出错**：{msg}\n')
        if report:
            log_append(f'{stamp} 本轮出错：{msg}', REPAIR_LOG_MARK, title, replace=True)
        raise
    stop.set()
    th.join(5)
    md = repair_md(repair.progress(), res)
    push(md)
    g = res['gaps']
    new = [x for x in res['out'] if x.get('status') == '已补并上传']
    errs = [*res.get('crashed', []), *res['probe_err'], *res['tail_err'], *res['fix_err'], *g['err'],
            *([res['save_err']] if res['save_err'] else [])]
    line = (f"{stamp} 整天：新补 {len(new)}"
            + ('（' + '，'.join(f"{x['rel'].rsplit('/', 1)[1]} {'、'.join(x.get('fixed', []))}" for x in new[:5]) + '）' if new else '')
            + f"，移出 {res['done']}，仍无数据 {res['nodata']}，超时 {res['skipped']}，还剩 {res['days_left']} · "
            f"部分：{g['files']} 个文件补上 {g['fixed']} 个合约·日，还剩 {g['left']} · 出错 {len(errs)}"
            + ''.join(f'\n  - {s}' for s in errs[:5]))
    print(line, flush=True)
    if report:
        log_append(line, REPAIR_LOG_MARK, title, replace=True)
    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            f.write(f"left={res['left']}\nfixed={len(new) + g['fixed']}\n")
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(md.replace(REPAIR_MARK, '') + '\n')
    return 0


def probe(report: bool):
    """开跑前的一次性测速（检出的代码里有 PROBE_FLAG 时）：download/probe_band.py，硬限 PROBE_LIMIT 秒，
    与下载同一会话、先后串行；汇总行发到 issue #10（日志要等整个 job 结束才能下载）。用完删掉 PROBE_FLAG 再推送。"""
    cmd = [sys.executable, '-B', str(R.IB2 / 'download' / 'probe_band.py')]
    try:
        out = subprocess.run(cmd, cwd=R.IB2, capture_output=True, text=True, encoding='utf-8', errors='replace',
                             timeout=PROBE_LIMIT, check=False).stdout
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b'').decode('utf-8', 'replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
        out += f'\n超过 {PROBE_LIMIT}s，已停'
    print(out, flush=True)
    lines = out.splitlines()
    keep = [s for s in lines if not s.startswith('  ')] + ['', '逐请求（前 40 行）：'] + \
           [s for s in lines if s.startswith('  ')][:40]
    if report:
        try:
            log_append(f'#### {datetime.now(BJ):%Y-%m-%d %H:%M} [{src()}] 1 秒报价带测速（probe_band.py）\n```\n'
                       + '\n'.join(keep)[:20000] + '\n```')
        except Exception as e:  # noqa: BLE001  评论发不出去不影响下载
            print(f'WARN 测速评论失败：{str(e)[:200]}', flush=True)


def pull_pool():
    """B11 名单的正本在 bucket（_meta/pool/pool.json）：拉回本目录后重读 manifest，B11 按名单展开；还没有名单就是占位批。"""
    if M.POOL_FILE.exists():
        return
    tmp = R.IB2 / 'temp' / 'pool_pull'
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', f'hf://buckets/{R.BUCKET}/_meta/pool/pool.json', str(tmp / 'pool.json')])
    except RuntimeError as e:
        print(f'B11 名单还没有（或拉取失败，按没有处理）：{str(e)[-160:]}', flush=True)
        return
    if (tmp / 'pool.json').is_file():
        shutil.copyfile(tmp / 'pool.json', M.POOL_FILE)
        import importlib
        importlib.reload(M)
        print(f'B11 名单：{len(M.load_pool() or [])} 只', flush=True)


def ref_summary() -> str:
    """B13 跑完后本目录 ref.json 的一句话汇总（refdata.summary_line）；读不到就说读不到。"""
    try:
        import refdata
        return refdata.summary_line(json.loads(M.REF_FILE.read_text(encoding='utf-8')))
    except Exception as e:  # noqa: BLE001
        return f'汇总读不到（{type(e).__name__}）'


def pull_ref():
    """B13 的汇总正本在 bucket（_meta/ref/ref.json）：拉回本目录后重读 manifest，已有就不再排 B13。"""
    if M.REF_FILE.exists():
        return
    tmp = R.IB2 / 'temp' / 'ref_pull'
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', f'hf://buckets/{R.BUCKET}/_meta/ref/ref.json', str(tmp / 'ref.json')])
    except RuntimeError as e:
        print(f'B13 参考数据还没下（或拉取失败，按没下处理）：{str(e)[-160:]}', flush=True)
        return
    if (tmp / 'ref.json').is_file():
        shutil.copyfile(tmp / 'ref.json', M.REF_FILE)
        import importlib
        importlib.reload(M)
        print(f'B13 参考数据已下：{ref_summary()}', flush=True)


def dec_summary() -> str:
    """B15 跑完后本目录 dec.json 的一句话（dec.summary_line）；读不到就说读不到。"""
    try:
        import dec
        return dec.summary_line(json.loads(M.DEC_FILE.read_text(encoding='utf-8')))
    except Exception as e:  # noqa: BLE001
        return f'进度读不到（{type(e).__name__}）'


def pull_dec():
    """B15 的进度正本在 bucket（_meta/partial/dec.json）：拉回本目录后重读 manifest，12-31 已下进来就不再排 B15。"""
    if M.DEC_FILE.exists():
        return
    tmp = R.IB2 / 'temp' / 'dec_pull'
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', f'hf://buckets/{R.BUCKET}/_meta/partial/dec.json', str(tmp / 'dec.json')])
    except RuntimeError as e:
        print(f'B15 12 月还没下过（或拉取失败，按没下处理）：{str(e)[-160:]}', flush=True)
        return
    if (tmp / 'dec.json').is_file():
        shutil.copyfile(tmp / 'dec.json', M.DEC_FILE)
        import importlib
        importlib.reload(M)
        print(f'B15 {dec_summary()}', flush=True)


def resume_repair():
    """正式下载期间补漏只在每轮开头插空（repair_sweep），单独的 theta-repair 链停着（两条链抢同一个会话、互相顶掉排队的轮）。
    全部批次完成后把它重新打开并派一轮，补漏接着自己跑。"""
    repo = os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        return
    gh('-X', 'PUT', f'repos/{repo}/actions/workflows/theta-repair.yml/enable')
    gh('-X', 'POST', f'repos/{repo}/actions/workflows/theta-repair.yml/dispatches', '-f', 'ref=main',
       '-f', 'inputs[chain]=1')
    print('已重新打开 theta-repair 并派一轮', flush=True)


def ensure_tdx(version: str = TDX_VERSION) -> bool:
    """Actions 上把当前解释器的 thetadatadx-py 换成 version（还没 import 它之前调）；已是这一版、不在 Actions 或没有 uv 时不动。
    装失败抛出：宁可这一轮不跑，也不用旧版混着下。返回是否换过。"""
    from importlib.metadata import PackageNotFoundError, version as installed
    try:
        have = installed('thetadatadx-py')
    except PackageNotFoundError:
        have = None
    if have == version or not os.environ.get('GITHUB_ACTIONS') or not shutil.which('uv'):
        return False
    subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, f'thetadatadx-py=={version}'], check=True,
                   timeout=600)
    print(f'thetadatadx-py {have} → {version}', flush=True)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--tier', nargs='+', default=None, help='只跑这些档（默认全部 B0–B4；B0 下载机经代理传不动，2026-12-01 起也由云端补齐，远端已有的块自动跳过）')
    ap.add_argument('--only', nargs='+', default=None, help='只跑这些批')
    ap.add_argument('--budget-min', type=float, default=320, help='本轮下载的时间预算（分钟），到点收尾')
    ap.add_argument('--report', action='store_true', help='更新 issue #10 的状态评论；批次完成、测速结果追加到记录评论（LOG_MARK），不另发评论')
    ap.add_argument('--zstd-level', type=int, default=3, help='盘中月文件的 zstd 级别（默认 3；不是 19 时登记给 recompress.py 重压）')
    ap.add_argument('--local', action='store_true', help='下载机常驻跑：日分片留本地 .parts，不中途 / 收尾推 bucket _parts')
    ap.add_argument('--repair-round', type=float, default=None, metavar='BUDGET_S',
                    help='theta-repair 的一轮：补整天与部分缺失，预算 BUDGET_S 秒；配 --report 每分钟更新 issue 状态评论')
    a = ap.parse_args(argv)
    ensure_tdx()
    if a.repair_round is not None:
        return repair_round(a.report, a.repair_round)
    global ZSTD, LOCAL, REPORT
    ZSTD, LOCAL, REPORT = a.zstd_level, a.local, a.report
    if a.only == ['REPAIR']:            # 补整天缺失（repair.py，目标在 repair_targets.json）；跑完本轮结束，不下批次
        _hf_lib()
        import repair
        return repair.main([])
    if not a.only and not LOCAL:
        repair_sweep(a.report)
    pull_pool()
    pull_ref()
    pull_dec()
    rows = R.select(a.tier, a.only)
    st = State(a.budget_min * 60)
    print(f'下载队列（{src()}）：{len(rows)} 批，时间预算 {a.budget_min:.0f} 分钟', flush=True)
    if PROBE_FLAG.exists():
        probe(a.report)
    plans = overview(rows, st)
    done = sum(v[0] for v in st.batches.values())
    print(f'远端已完成 {done}/{sum(v[1] for v in st.batches.values())} 块', flush=True)
    threads = [threading.Thread(target=downloader, args=(rows, plans, st, a.report), name='download'),
               threading.Thread(target=uploader, args=(st,), name='upload')]
    mon = threading.Thread(target=monitor, args=(st, a.report), name='monitor', daemon=True)
    mon.start()
    threading.Thread(target=guard, args=(st,), name='guard', daemon=True).start()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if not LOCAL:
        stash_parts(st, st.parts_clean)          # 本机：.parts 留在原地，下一轮 thetadl 直接续下
    st.all_done.set()
    mon.join(TICK + 30)
    if st.complete and all(v[2] in ('完成',) for v in st.batches.values()):
        DONE_FLAG.write_text(f'{datetime.now(BJ):%Y-%m-%d %H:%M}\n', encoding='utf-8')
        print('全部批次完成：写 ALL_DONE', flush=True)
        if a.report:
            comment_new(f'[{src()}] 下载队列：全部批次已下载并同步核对完成')
            if not a.only and not M.dec_state().get('ended'):
                resume_repair()             # 订阅已停（B15 探到拒绝访问）就不再开补漏链：开了也只会一直被拒
    return 0


if __name__ == '__main__':
    sys.exit(main())
