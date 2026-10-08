"""ThetaData 快速下载器（免费档友好，可反复执行、断点续传）。

提速手段（按收益排序）：
  1. 按需过滤：max_dte / right 可减少数据；strike_range 可能反而变慢，不自动启用。
  2. 有界流水线：网络并发固定 1；--workers 只控制在途结果数，下一次请求可与上一块写盘重叠。
  3. 自适应切块：先按大块请求（减少请求数）；服务端报"请求太大"就自动二分重试。
  4. 增量续传：整块缓存、无数据标记、分片检查点；_partial 按明确的覆盖水位补新日期。

FREE 账户并发=1。本机协作入口共用请求锁，--cache 不改变锁的范围。
官网并发页说不限 RPM，订阅页仍写 20 RPM；默认保守取 20，--rpm 0 可显式取消主动节流。
跨机器或其它未接入 request_slot 的程序仍需避免同时请求同一账户。

用法：
  python thetadl.py option-eod SPXW QQQ --max-dte 60 [--strike-range 40] [--chunk month] [--plan]
  python thetadl.py stock-eod SPY QQQ --start 2024-01-01
  python thetadl.py events data/theta/earn/_events.parquet --max-dte 21
    （events 文件列：sym, entry, exit；每行一次请求，文件名 {sym}_{entry:%Y%m%d}.parquet，与 sellput/explore/opt/earn_bt.py 兼容）
在 IB2 根目录运行；缓存默认写到 data/theta/<SYM>/（events 写到 data/theta/earn/）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl

HERE = Path(__file__).resolve().parent
CACHE = HERE / "data" / "theta"
ENV = HERE / ".env"
FIRST = date(2023, 6, 1)        # 免费档期权/股票历史起点
DEFAULT_RPM = 20.0
REQUEST_LOCK = Path(tempfile.gettempdir()) / 'thetadata-free-request.lock'
_REQUEST_MUTEX = threading.Lock()
_CLIENT_MUTEX = threading.Lock()
_CLIENT = None


def et_today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def last_complete_day() -> date:
    """ThetaData 按美东日期判断"未来"，当天 EOD 可能还没出 → 最多取到美东昨天。"""
    return et_today() - timedelta(days=1)


# ------------------------------------------------------------------ 限速与锁

class RateLimiter:
    """全局限速：相邻两次请求至少间隔 60/rpm 秒（线程安全）。"""

    def __init__(self, rpm: float):
        if not math.isfinite(rpm) or rpm < 0:
            raise ValueError('rpm 必须是有限非负数；0 表示不主动限速')
        self.gap = 60.0 / rpm if rpm else 0.0
        self.next = 0.0
        self.lock = threading.Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            if self.next > now:
                time.sleep(self.next - now)
            self.next = time.monotonic() + self.gap


@contextmanager
def _locked_file(path: Path, blocking=True):
    # 不删除锁文件，避免 unlink/recreate 导致两个进程锁住不同的文件。
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as f:
        while True:
            try:
                f.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError):
                if not blocking:
                    raise
                time.sleep(0.05)
        try:
            yield f
        finally:
            f.seek(0)
            if os.name == 'nt':
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


@contextmanager
def request_slot(rpm: float = DEFAULT_RPM):
    # 本机协作入口共用一个槽，直到 SDK 完整消费响应流才释放。
    gap = RateLimiter(rpm).gap
    with _REQUEST_MUTEX, _locked_file(REQUEST_LOCK) as f:
        f.seek(0)
        raw = f.read().strip()
        next_start = float(raw) if raw else 0.0
        delay = next_start - time.time()
        if delay > 0:
            time.sleep(delay)
        f.seek(0)
        f.truncate()
        f.write(f'{time.time() + gap:.9f}\n'.encode())
        f.flush()
        yield


class SingleSession:
    """锁文件：同一 cache 目录下同时只允许一个下载进程。进程已死的旧锁自动清理。"""

    def __init__(self, cache: Path = CACHE):
        self.path = cache / ".thetadl.lock"

    def __enter__(self):
        self._lock = _locked_file(self.path, blocking=False)
        try:
            self._file = self._lock.__enter__()
        except (BlockingIOError, PermissionError):
            raise SystemExit('另一个 thetadl 下载进程正在运行。') from None
        self._file.seek(0)
        raw = self._file.read().strip()
        pid = int(raw) if raw.isdigit() else 0
        if pid and pid != os.getpid() and _pid_alive(pid):
            self._lock.__exit__(None, None, None)
            raise SystemExit(f'另一个旧版下载进程正在运行（pid {pid}）。')
        self._file.seek(0)
        self._file.truncate()
        self._file.write(str(os.getpid()).encode())
        self._file.flush()
        return self

    def __exit__(self, *exc):
        self._file.seek(0)
        self._file.truncate()
        self._file.write(b'\n')
        self._file.flush()
        self._lock.__exit__(*exc)


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except ImportError:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


# ------------------------------------------------------------------ 错误分类

def _kind(e: Exception) -> str:
    """nodata / denied / large / transient / fatal"""
    code = getattr(e, 'code', None)
    code = code() if callable(code) else code
    status = getattr(getattr(e, 'response', None), 'status_code', None)
    s = f'{type(e).__name__} {code} {status} {e}'
    if "NoData" in s or "No data found" in s or "NO_DATA" in s:
        return "nodata"
    if status in (401, 403) or any(k in s for k in ('PERMISSION_DENIED', 'UNAUTHENTICATED')) or 'subscription' in s.lower():
        return "denied"
    if "LARGE_REQUEST" in s or "too much data" in s.lower() or "too large" in s.lower():
        return "large"
    if any(k in s for k in ("UNAVAILABLE", "DEADLINE_EXCEEDED", "RESOURCE_EXHAUSTED", "OS_LIMIT", "429",
                            "DISCONNECTED", "INTERNAL", "Connection", "timed out", "Timeout")):
        return "transient"
    return "fatal"


# ------------------------------------------------------------------ 端点

def _slim_option(raw: pl.DataFrame) -> pl.DataFrame:
    return raw.select(
        pl.col("created").dt.date().alias("date"), pl.col("expiration").str.to_date(), "strike",
        pl.col("right").str.slice(0, 1).alias("right"), "bid", "ask", "close", "volume", "bid_size", "ask_size",
    ).sort("date", "expiration", "right", "strike")


def _slim_stock(raw: pl.DataFrame) -> pl.DataFrame:
    return raw.select(pl.col("created").dt.date().alias("date"), "open", "high", "low", "close", "volume").sort("date")


def fetch_option_eod(client, sym, a, b, p):
    raw = client.option_history_eod(start_date=a, end_date=b, symbol=sym, expiration="*", right=p.get("right", "both"),
                                    max_dte=p.get("max_dte"), strike_range=p.get("strike_range"))
    return raw


def fetch_stock_eod(client, sym, a, b, p):
    return client.stock_history_eod(sym, a, b)


ENDPOINTS = {"option-eod": fetch_option_eod, "stock-eod": fetch_stock_eod, "events": fetch_option_eod}
MAX_DAYS = {"stock-eod": 365}      # 单次请求最多跨的日历天数（服务端限制；实测 stock EOD 365 天）


# ------------------------------------------------------------------ 任务

TRANSFORMS = {'option-eod': _slim_option, 'stock-eod': _slim_stock, 'events': _slim_option}


def _atomic_parquet(df: pl.DataFrame, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    try:
        df.write_parquet(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _atomic_json(data: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.json.tmp')
    try:
        tmp.write_text(json.dumps(data, sort_keys=True), encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

@dataclass
class Job:
    endpoint: str
    sym: str
    a: date
    b: date
    path: Path                     # 目标 parquet（整块）
    params: dict = field(default_factory=dict)
    partial: bool = False          # 区间还没走完：存 _partial，下次重下

    @property
    def out(self) -> Path:
        return self.path.with_name(self.path.stem + "_partial.parquet") if self.partial else self.path

    @property
    def nodata(self) -> Path:
        return self.path.with_suffix(".nodata")

    @property
    def progress(self) -> Path:
        return self.path.with_suffix('.progress.json')

    def identity(self):
        return {'endpoint': self.endpoint, 'sym': self.sym, 'start': self.a.isoformat(), 'params': self.params}

    @property
    def partdir(self) -> Path:
        key = hashlib.sha256(json.dumps(self.identity(), sort_keys=True).encode()).hexdigest()[:16]
        return self.path.with_suffix('.parts') / key

    @property
    def partial_path(self) -> Path:
        return self.path.with_name(self.path.stem + '_partial.parquet')

    def coverage(self):
        try:
            state = json.loads(self.progress.read_text(encoding='utf-8'))
            through = date.fromisoformat(state['through'])
            if state['identity'] != self.identity() or not self.a <= through <= self.b:
                return None
            if state['rows']:
                rows = pl.scan_parquet(self.partial_path).select(pl.len()).collect().item()
                if rows < state['rows']:
                    return None
            return state
        except (OSError, ValueError, KeyError, TypeError, pl.exceptions.PolarsError):
            return None

    def done(self) -> bool:
        """已缓存：文件存在且不是残缺的（旧下载器非原子写入，崩溃时会留下 0 字节文件）。"""
        if not self.partial:
            if self.nodata.exists():
                return True
            try:
                pl.read_parquet_schema(self.path)
                return True
            except (OSError, pl.exceptions.PolarsError):
                return False
        state = self.coverage()
        return bool(state and state['through'] == self.b.isoformat())


def _chunks(start: date, end: date, chunk: str):
    """把 [start, end] 按自然 月/季/年/周 切块（块的名义区间，截到 end）。"""
    if chunk == "day":
        d = start
        while d <= end:
            yield d, d
            d += timedelta(days=1)
        return
    if chunk == "week":
        d = start - timedelta(days=start.weekday())
        while d <= end:
            yield max(d, start), min(d + timedelta(days=6), end)
            d += timedelta(days=7)
        return
    step = {"month": 1, "quarter": 3, "year": 12}[chunk]
    m = date(start.year, (start.month - 1) // step * step + 1, 1) if step > 1 else date(start.year, start.month, 1)
    while m <= end:
        mm = m.month - 1 + step
        nxt = date(m.year + mm // 12, mm % 12 + 1, 1)
        yield max(m, start), min(nxt - timedelta(days=1), end)
        m = nxt


def _tag(a: date, b: date, chunk: str, whole: bool) -> str:
    """整月块（含"被今天截断、之后会补齐"的当月块）用 YYYYMM，与 data.py 的缓存名兼容；其余写明区间。"""
    return f"{a:%Y%m}" if chunk == "month" and a.day == 1 and whole else f"{a:%Y%m%d}_{b:%Y%m%d}"


def plan_series(endpoint, syms, start, end, chunk, params, cache: Path) -> list[Job]:
    """option-eod / stock-eod：每个标的按块生成任务。option-eod 按月的文件名与 data.py 缓存兼容。"""
    today_cut = last_complete_day()
    end = min(end, today_cut)
    jobs = []
    for sym in syms:
        for a, b in _chunks(max(start, FIRST), end, chunk):
            nominal_end = _chunk_end(a, chunk)
            partial = b < nominal_end and b >= today_cut      # 被"今天"截断：存 _partial，下次补齐
            whole = b == nominal_end or partial               # 被 --end 截断的块不是整块，文件名写明区间
            if endpoint == "option-eod":
                sr = f"_sr{params['strike_range']}" if params.get("strike_range") else ""
                rt = "" if params.get("right", "both") == "both" else f"_{params['right']}"
                name = f"{sym}_eod{sr}{rt}_dte{params.get('max_dte')}_{_tag(a, b, chunk, whole)}.parquet"
            else:
                name = f"{sym}_stock_eod_{_tag(a, b, chunk, whole)}.parquet"
            jobs.append(Job(endpoint, sym, a, b, cache / sym / name, params, partial=partial))
    return jobs


def _chunk_end(a: date, chunk: str) -> date:
    for _, b in _chunks(a, a + timedelta(days=400), chunk):
        return b


def plan_events(file: Path, params, out: Path) -> list[Job]:
    if not file.exists():
        raise SystemExit(f"事件文件不存在：{file}（财报事件可用 earn_dl.events() 离线生成）")
    ev = pl.read_parquet(file) if file.suffix == ".parquet" else pl.read_csv(file, try_parse_dates=True)
    ev = ev.filter(pl.col("exit") <= last_complete_day())
    return [Job("events", r["sym"], r["entry"], r["exit"], out / f"{r['sym']}_{r['entry']:%Y%m%d}.parquet", params)
            for r in ev.iter_rows(named=True)]


# ------------------------------------------------------------------ 执行

class Downloader:
    def __init__(self, client, rpm: float = DEFAULT_RPM, retries: int = 4, log=print):
        RateLimiter(rpm)  # 校验在任何网络调用前执行。
        if retries < 0:
            raise ValueError('retries 不能为负数')
        self.client, self.rpm, self.retries, self.log = client, rpm, retries, log
        self.limits = {}
        self.requests = self.retried = self.resumed_parts = 0

    def _call(self, job: Job, a: date, b: date, checkpoint=False) -> pl.DataFrame | None:
        part = job.partdir / f'{a:%Y%m%d}_{b:%Y%m%d}.parquet'
        if checkpoint:
            if part.with_suffix('.nodata').exists():
                self.resumed_parts += 1
                return None
            if part.exists():
                try:
                    df = pl.read_parquet(part)
                    self.resumed_parts += 1
                    return df
                except (OSError, pl.exceptions.PolarsError):
                    pass
        key = (job.endpoint, job.sym, json.dumps(job.params, sort_keys=True))
        limit = self.limits.get(key, MAX_DAYS.get(job.endpoint))
        if limit and (b - a).days >= limit:
            frames = []
            start = a
            while start <= b:
                end = min(b, start + timedelta(days=limit - 1))
                df = self._call(job, start, end, checkpoint=True)
                if df is not None and not df.is_empty():
                    frames.append(df)
                start = end + timedelta(days=1)
            return pl.concat(frames) if frames else None
        for attempt in range(self.retries + 1):
            try:
                with request_slot(self.rpm):
                    self.requests += 1
                    raw = ENDPOINTS[job.endpoint](self.client, job.sym, a, b, job.params)
                # SDK 已完整读取 gRPC 流；本地变换不占用账户请求槽。
                df = TRANSFORMS[job.endpoint](raw) if not raw.is_empty() else None
                break
            except Exception as e:  # noqa: BLE001
                kind = _kind(e)
                if kind == 'nodata':
                    df = None
                    break
                if kind == 'large' and a < b:
                    mid = a + (b - a) // 2
                    self.limits[key] = (mid - a).days + 1
                    self.log(f'  split {job.sym} {a}..{b}')
                    frames = [self._call(job, a, mid, True), self._call(job, mid + timedelta(days=1), b, True)]
                    frames = [p for p in frames if p is not None and not p.is_empty()]
                    return pl.concat(frames) if frames else None
                if kind == 'transient' and attempt < self.retries:
                    delay = min(60, 5 * 2 ** attempt)
                    response = getattr(e, 'response', None)
                    retry_after = getattr(response, 'headers', {}).get('Retry-After')
                    if retry_after:
                        try:
                            delay = max(delay, float(retry_after))
                        except ValueError:
                            from email.utils import parsedate_to_datetime
                            try:
                                delay = max(delay, parsedate_to_datetime(retry_after).timestamp() - time.time())
                            except (TypeError, ValueError, OverflowError):
                                pass
                    self.retried += 1
                    self.log(f'  retry {job.sym} {a}..{b} in {delay}s: {str(e)[:100]}')
                    time.sleep(delay)
                    continue
                raise
        if checkpoint:
            if df is None:
                part.parent.mkdir(parents=True, exist_ok=True)
                part.with_suffix('.nodata').touch()
            else:
                _atomic_parquet(df, part)
        return df

    def _prepare(self, job):
        start, frames = job.a, []
        state = job.coverage()
        if state:
            through = date.fromisoformat(state['through'])
            if state['rows']:
                frames.append(pl.read_parquet(job.partial_path).filter(pl.col('date') <= through))
            start = through + timedelta(days=1)
        if start <= job.b:
            df = self._call(job, start, job.b)
            if df is not None and not df.is_empty():
                frames.append(df)
        if not frames:
            return None
        return pl.concat(frames)

    def _finish(self, job, df, t0):
        job.path.parent.mkdir(parents=True, exist_ok=True)
        rows = 0 if df is None else df.height
        if rows:
            _atomic_parquet(df, job.out)
            job.nodata.unlink(missing_ok=True)
        elif not job.partial:
            job.nodata.touch()
        if job.partial:
            if not rows:
                job.partial_path.unlink(missing_ok=True)
            _atomic_json({'identity': job.identity(), 'through': job.b.isoformat(), 'rows': rows}, job.progress)
        else:
            job.partial_path.unlink(missing_ok=True)
            job.progress.unlink(missing_ok=True)
        # 只清理本任务的成功分片；失败时保留用于下次恢复。
        if job.partdir.exists():
            for p in job.partdir.iterdir():
                if p.suffix in ('.parquet', '.nodata'):
                    p.unlink()
            job.partdir.rmdir()
            try:
                job.partdir.parent.rmdir()
            except OSError:
                pass
        return job, rows, time.monotonic() - t0

    def run_job(self, job: Job) -> tuple[Job, int, float]:
        t0 = time.monotonic()
        return self._finish(job, self._prepare(job), t0)

    def run(self, jobs: list[Job], workers: int = 2) -> dict:
        if not isinstance(workers, int) or workers < 1:
            raise ValueError('workers 必须至少为 1；它只控制本地写盘流水线')
        unique = {}
        for job in jobs:
            key = job.out.resolve()
            if key in unique and job != unique[key]:
                raise ValueError(f'冲突的任务输出路径：{key}')
            unique[key] = job
        todo = [j for j in unique.values() if not j.done()]
        stats = {'ok': 0, 'rows': 0, 'fail': [], 'cached': len(unique) - len(todo), 'stopped': 0}
        self.log(f'{len(unique)} 块，已缓存 {stats["cached"]}，待下 {len(todo)}（网络并发=1，流水线={workers}）')
        t0 = time.monotonic()
        before = self.requests, self.retried, self.resumed_parts
        def failure(job, error):
            stats['fail'].append((job.sym, job.a, job.b, f'{type(error).__name__} {str(error)[:200]}'))
            self.log(f'FAIL {job.sym} {job.a}..{job.b} {_kind(error)}: {str(error)[:160]}')
        def collect(pending, all_done=False):
            finished = list(pending) if all_done else wait(pending, return_when=FIRST_COMPLETED).done
            for future in finished:
                job = pending.pop(future)
                try:
                    _, rows, seconds = future.result()
                    stats['ok'] += 1
                    stats['rows'] += rows
                    count = stats['ok'] + len(stats['fail'])
                    self.log(f'[{count}/{len(todo)}] {job.sym} {job.a}..{job.b} rows={rows} {seconds:.1f}s')
                except Exception as error:
                    failure(job, error)
        # 主线程是唯一网络生产者；仅本地写盘交给后台。缓存结果数也有上限。
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='theta-write') as pool:
            pending = {}
            for i, job in enumerate(todo):
                while len(pending) >= workers:
                    collect(pending)
                try:
                    started = time.monotonic()
                    df = self._prepare(job)
                    pending[pool.submit(self._finish, job, df, started)] = job
                except Exception as error:
                    failure(job, error)
                    if _kind(error) == 'denied':
                        stats['stopped'] = len(todo) - i - 1
                        break
            collect(pending, all_done=True)
        stats.update(requests=self.requests - before[0], retries=self.retried - before[1],
                     resumed_parts=self.resumed_parts - before[2], seconds=time.monotonic() - t0)
        self.log(f'完成 {stats["ok"]} 块 {stats["rows"]} 行，失败 {len(stats["fail"])}，请求 {stats["requests"]} 次，{stats["seconds"]:.1f}s')
        return stats


def make_client():
    global _CLIENT
    with _CLIENT_MUTEX:
        if _CLIENT is None:
            from thetadata import ThetaClient
            _CLIENT = ThetaClient(dotenv_path=ENV, dataframe_type='polars')
        return _CLIENT


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("endpoint", choices=sorted(ENDPOINTS))
    ap.add_argument("targets", nargs="+", help="标的列表；events 模式为事件文件路径")
    ap.add_argument("--start", type=date.fromisoformat, default=FIRST)
    ap.add_argument("--end", type=date.fromisoformat, default=None)
    ap.add_argument("--chunk", default="month", choices=["day", "week", "month", "quarter", "year"])
    ap.add_argument("--max-dte", type=int, default=None)
    ap.add_argument("--strike-range", type=int, default=None, help="只要 ATM 附近 N 个行权价（服务端过滤）")
    ap.add_argument("--right", default="both", choices=["both", "call", "put"])
    ap.add_argument('--workers', type=int, default=2, help='在途结果上限，默认 2；网络并发始终为 1')
    ap.add_argument('--rpm', type=float, default=DEFAULT_RPM, help='默认 20（官网订阅页保守值）；0 取消主动节流')
    ap.add_argument('--retries', type=int, default=4, help='每个分片的瞬时错误重试次数')
    ap.add_argument("--cache", type=Path, default=CACHE)
    ap.add_argument("--out", type=Path, default=None, help="events 模式输出目录")
    ap.add_argument("--plan", action="store_true", help="只列出要下的块，不联网")
    a = ap.parse_args(argv)
    if a.workers < 1 or a.retries < 0 or not math.isfinite(a.rpm) or a.rpm < 0:
        ap.error('workers >= 1、retries >= 0、rpm 必须是有限非负数')
    if a.max_dte is not None and a.max_dte <= 0:
        ap.error('max-dte 必须大于 0（SDK 将 0 解释为不限制）')
    if a.strike_range is not None and a.strike_range <= 0:
        ap.error('strike-range 必须大于 0')
    if a.end is not None and a.start > a.end:
        ap.error('start 不能晚于 end')
    if a.endpoint == 'events' and len(a.targets) != 1:
        ap.error('events 只接受一个事件文件')
    params = {"max_dte": a.max_dte, "strike_range": a.strike_range, "right": a.right}
    if a.endpoint == "events":
        jobs = plan_events(Path(a.targets[0]), params, a.out or a.cache / "earn")
    else:
        jobs = plan_series(a.endpoint, a.targets, a.start, a.end or last_complete_day(), a.chunk, params, a.cache)
    todo = [j for j in jobs if not j.done()]
    if a.plan:
        pacing = f'{a.rpm:g} RPM' if a.rpm else '不主动节流'
        print(f'{len(jobs)} 块，已缓存 {len(jobs) - len(todo)}，待下 {len(todo)}；网络并发=1，{pacing}，流水线={a.workers}')
        for j in todo[:20]:
            print(f"  {j.sym} {j.a}..{j.b} -> {j.out.relative_to(a.cache) if j.out.is_relative_to(a.cache) else j.out}")
        if len(todo) > 20:
            print(f"  ... 另 {len(todo) - 20} 块")
        return 0
    if not todo:
        print('所有请求区间均已缓存；未创建网络客户端。')
        return 0
    with SingleSession():
        stats = Downloader(make_client(), rpm=a.rpm, retries=a.retries, log=lambda s: print(s, flush=True)).run(jobs, a.workers)
    return 1 if stats["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
