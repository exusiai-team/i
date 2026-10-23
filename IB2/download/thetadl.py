"""ThetaData 原始下载器。
  期权 EOD、put EOD、OI、1 分钟报价 → data/extra 的 hive 月分区 <数据集>/underlying=<SYM>/year=/month=/（只下整月，见 plan_series）；
  股票 / 指数 EOD、at-time、非 1m 报价 → data/theta/raw/<SYM>/；events → data/theta/raw/earn/。

提速手段（按收益排序）：
  1. 已缓存原始块、.nodata 标记直接跳过；只含周末的区间不请求。绝不落盘派生子集。
  2. 按需过滤：max_dte / right 可减少数据；strike_range 可能反而变慢，不自动启用。
  3. 自适应切块：先按大块请求（减少请求数）；服务端报"请求太大"就自动二分重试。
     stock-eod 默认按年切（单次上限 365 天），期权默认按月（文件名与研究代码兼容）。
  4. 增量续传：分片检查点；_partial 按明确的覆盖水位补新日期，水位对各入口的参数写法不敏感。
  5. 有界流水线：网络并发 = 订阅档的请求槽数（FREE 1、VALUE 2）；--workers 只控制在途结果数，请求可与写盘重叠。

订阅档由 --tier 或环境变量 THETADATA_TIER 决定（默认 free），它决定历史起点 FIRST 与请求槽数 SLOTS；
认证后核对 SDK 返回的 options_subscription，账户档位低于声明档位时直接退出。
本机协作入口共用 N 个请求槽（N 个跨进程文件锁），--cache 不改变锁的范围。
以官方 Concurrent Requests 专页为准：不主动限制 RPM，并发按账户共享。
--rpm 可选，用于用户主动降低请求频率；默认 0。
跨机器或其它未接入 request_slot 的程序仍需避免同时请求同一账户。

落盘保留 SDK 全部列、类型、值和行序；研究代码用 load_range() 在内存按需生成视图。
本地超集只在读取时复用；缺块才下载，当期块按水位增量补齐，已覆盖时不联网。

用法（在 IB2 目录运行）：
  python download/thetadl.py option-eod SPXW QQQ --max-dte 60 [--tier value] [--strike-range 40] [--chunk month] [--plan]
  python download/thetadl.py option-eod SPXW:60 VIX:120 IWM:50    （每个标的单独的 max_dte）
  python download/thetadl.py put-eod SOXL QQQ --max-dte 45        （sellput 的 put 缓存：<SYM>_put_eod_dte<N>_<YYYYMM>）
  python download/thetadl.py stock-eod SPY QQQ --start 2024-01-01
  python download/thetadl.py events sellput/explore/theta_raw_refresh/_events.parquet --max-dte 21
    （events 文件列：sym, entry, exit；每行一次请求，文件名 {sym}_{entry:%Y%m%d}.parquet；事件表由 download/earn.py 生成）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl

from paths import ENV, EXTRA, THETA as CACHE, THETA_LEGACY
import hive

HERE = Path(__file__).resolve().parent
# 订阅档 → (SDK options_subscription 代码, 期权历史起点, 账户并发请求数)。
# 起点见 Subscriptions 页；并发见 https://thetadata.net/docs/Articles/Data-And-Requests/Concurrent-Requests.html
# value=1 为 2026-10-08 实测；free/standard/pro 的代码按档位顺序推定。
TIERS = {'free': (0, date(2023, 6, 1), 1), 'value': (1, date(2020, 1, 1), 2),
         'standard': (2, date(2016, 1, 1), 4), 'pro': (3, date(2012, 6, 1), 8)}
TIER = os.environ.get('THETADATA_TIER', 'free').strip().lower() or 'free'
if TIER not in TIERS:
    raise SystemExit(f'THETADATA_TIER={TIER!r} 无效，可选 {sorted(TIERS)}')
FIRST = TIERS[TIER][1]          # 当前档位的期权/股票历史起点
SLOTS = TIERS[TIER][2]          # 当前档位的账户并发请求数
DEFAULT_RPM = 0.0               # 官方并发页：不限每分钟次数，只限并发
REQUEST_LOCK = Path(tempfile.gettempdir()) / 'thetadata-request.lock'   # 节流水位；槽锁是同名 .<i>.lock
_CLIENT_MUTEX = threading.Lock()
_CLIENT = None


def et_today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def last_complete_day() -> date:
    """ThetaData 按美东日期判断"未来"，当天 EOD 可能还没出 → 最多取到美东昨天。"""
    return et_today() - timedelta(days=1)


# ------------------------------------------------------------------ 限速与锁

def _request_gap(rpm: float) -> float:
    if not math.isfinite(rpm) or rpm < 0:
        raise ValueError('rpm 必须是有限非负数；0 表示不主动限速')
    return 60.0 / rpm if rpm else 0.0


class RateLimiter:
    """全局限速：相邻两次请求至少间隔 60/rpm 秒（线程安全）。"""

    def __init__(self, rpm: float):
        self.gap = _request_gap(rpm)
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


def _slot_path(i: int) -> Path:
    return REQUEST_LOCK.with_name(f'{REQUEST_LOCK.stem}.{i}{REQUEST_LOCK.suffix}')


@contextmanager
def request_slot(rpm: float = DEFAULT_RPM, slots: int | None = None):
    # 本机协作入口共用 N 个槽（N 个固定路径的 OS 文件锁），直到 SDK 完整消费响应流才释放。
    # 每次 open 都是独立的文件描述，同进程的不同线程之间同样互斥，所以线程与进程共用一套槽。
    # 禁止为掩盖首包延迟向服务端预投多余请求：在途请求数不超过账户并发；官方并发页的排队说明针对 Terminal REST。
    gap = _request_gap(rpm)
    slots = slots or SLOTS
    if slots < 1:
        raise ValueError('slots 必须至少为 1')
    while True:
        for i in range(slots):
            held = _locked_file(_slot_path(i), blocking=False)
            try:
                held.__enter__()
                break
            except (BlockingIOError, PermissionError):
                continue
        else:
            time.sleep(0.05)
            continue
        break
    released = []

    def release():
        if not released:
            released.append(True)
            held.__exit__(None, None, None)
    try:
        if gap:
            with _locked_file(REQUEST_LOCK) as f:
                f.seek(0)
                raw = f.read().strip()
                next_start = float(raw) if raw else 0.0
                start = max(time.time(), next_start)
                f.seek(0)
                f.truncate()
                f.write(f'{start + gap:.9f}\n'.encode())
                f.flush()
            delay = start - time.time()
            if delay > 0:
                time.sleep(delay)
        _LOCAL.release_slot = release
        yield
    finally:
        _LOCAL.release_slot = None
        release()


def _stream_received():
    """thetadecode 收完整条响应流后调用：本线程的请求已不在途，提前放槽，解码与下一个请求重叠。
    _isolate 一个槽里要连发多次请求，进去时先摘掉钩子，槽留到全部发完。"""
    release = getattr(_LOCAL, 'release_slot', None)
    if release is not None:
        _LOCAL.release_slot = None
        release()


class SingleSession:
    """进程级 OS 锁，异常退出自动释放；文件保留，兼容旧版活跃 PID 检查。"""

    def __init__(self, cache: Path = THETA_LEGACY):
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
        # OS 文件锁已能挡住所有新版进程；这里只为挡旧版（不持锁、只写 PID）。
        # 容器重启后 PID 会被别的进程复用，所以必须确认该 PID 的命令行真是下载进程，否则视为陈旧锁。
        if pid and pid != os.getpid() and _is_legacy_downloader(pid):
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


def _is_legacy_downloader(pid: int) -> bool:
    """PID 存活且命令行含 thetadl（旧版 thetadl.py / baseline_thetadl.py），才算旧进程。
    run.py 等新版进程的子进程命令行含 theta 但持有 OS 文件锁，由锁本身挡住，不在这里误拦。"""
    if not _pid_alive(pid):
        return False
    try:
        import psutil
        cmd = ' '.join(psutil.Process(pid).cmdline())
    except ImportError:
        try:
            cmd = (Path(f'/proc/{pid}/cmdline').read_bytes()
                   .replace(b'\0', b' ').decode('utf-8', 'ignore'))
        except OSError:
            return False
    except Exception:
        return False
    return 'thetadl' in cmd.lower()


# ------------------------------------------------------------------ 错误分类

def _kind(e: Exception) -> str:
    """nodata / session / denied / large / corrupt / transient / fatal"""
    code = getattr(e, 'code', None)
    code = code() if callable(code) else code
    status = getattr(getattr(e, 'response', None), 'status_code', None)
    s = f'{type(e).__name__} {code} {status} {e}'
    if "NoData" in s or "No data found" in s or "NO_DATA" in s:
        return "nodata"
    if "Invalid session ID" in s:   # 同一账户在别处新登录会踢掉本会话；也偶见于刚登录时，先按瞬时错误重试
        return "session"
    if status in (401, 403) or any(k in s for k in ('PERMISSION_DENIED', 'UNAUTHENTICATED')) or 'subscription' in s.lower():
        return "denied"
    if "LARGE_REQUEST" in s or "too much data" in s.lower() or "too large" in s.lower():
        return "large"
    # 服务端某段数据损坏，重试同一请求必然再错（实测 RUTW 2021-03-04 的 INTERNAL 和 2022-08-01 的 INVALID_ARGUMENT）
    if "Corrupt FIT data" in s or "Wrong number of data fields" in s:
        return "corrupt"
    # 链路中途断开（本机经代理时常见，2026-10-11 小请求也有 1/3 断），不是服务端过载：立刻重连重发，不走指数退避
    if "Stream removed" in s or "End of TCP stream" in s:
        return "dropped"
    if any(k in s for k in ("UNAVAILABLE", "DEADLINE_EXCEEDED", "RESOURCE_EXHAUSTED", "OS_LIMIT", "429",
                            "DISCONNECTED", "INTERNAL", "Connection", "timed out", "Timeout")):
        return "transient"
    return "fatal"


# ------------------------------------------------------------------ 端点

# 读原始列时逐行最贵的两步（#114，IWM 1 分钟报价一年 8000 万行，polars 2.0.0）：
# - expiration 文本转日期：不给格式时每块先推断格式，0.89 s；写明 %Y-%m-%d 0.13 s。2026-10-22 查遍 47,648 个带 expiration 的
#   原始文件，每个行组的 min / max 都是 YYYY-MM-DD；格式不符时 strict 报错，不会静默变值。
# - 美东钟点：tz 列的 .dt.date() / .dt.time() 各自逐行换算一遍时区（各 0.33 s）。先 replace_time_zone(None) 换成美东墙钟、
#   不带时区，同一个 select 里只算一次（CSE），之后取日期、钟点是整数运算。
# 两处与原写法逐值相同（2024-01..06 IWM 3770 万行含夏令时切换，DataFrame.equals）。
def _exp() -> pl.Expr:
    return pl.col("expiration").str.to_date("%Y-%m-%d")


def _ny(name: str = "timestamp", span: tuple | None = None) -> pl.Expr:
    """美东墙钟（不带时区）：盘中端点的交易日与钟点从这里取。
    span = (起, 止, 时间单位)，起止是 UTC 的该单位整数：列带时区、行都落在 [起, 止) 内时（_clock），改成 UTC 整数加上
    区间内的偏移（区间里至多一两次夏令时切换，写成 when 链），不再逐行查时区表。2026-10-22 SPY 2026-03 一个月 2366 万行
    取日期 + 钟点 0.125 → 0.030 s；与不给 span 的写法逐值相同（1990–2040 每一分钟、真实文件）。
    不要换成全段切换表上的 search_sorted / gather：流式引擎里反而慢 1.5–8 倍。"""
    if span is None:
        return pl.col(name).dt.convert_time_zone("America/New_York").dt.replace_time_zone(None)
    a, b, unit = span
    k = {"ms": 1, "us": 1000, "ns": 1_000_000}[unit]
    first, switches = _tz_switches("America/New_York", a // k, -(-b // k))
    t = pl.col(name).dt.epoch(unit)                     # 带时区列的物理值就是 UTC
    off = pl.lit(first * k, pl.Int64)
    for at, o in switches:                               # 后面的切换包在外层
        off = pl.when(t >= at * k).then(pl.lit(o * k, pl.Int64)).otherwise(off)
    return (t + off).cast(pl.Datetime(unit))


@lru_cache(maxsize=4096)
def _tz_switches(tz: str, a_ms: int, b_ms: int) -> tuple[int, tuple]:
    """tz 在 UTC 毫秒 [a, b) 内的 (起点偏移毫秒, ((切换时刻毫秒, 切换后偏移毫秒), …))。
    逐小时取样，偏移变了再二分到毫秒（同一小时里切换两次的时区不支持；美东都在整点切换）。"""
    z = ZoneInfo(tz)
    off = lambda ms: round(datetime.fromtimestamp(ms / 1000, z).utcoffset().total_seconds() * 1000)
    pts = [*range(a_ms, b_ms, 3_600_000), b_ms - 1]
    first = cur = off(pts[0])
    out = []
    for p, q in zip(pts, pts[1:]):
        o = off(q)
        if o != cur:
            lo, hi = p, q                                # off(lo) == cur，off(hi) == o
            while hi - lo > 1:
                mid = (lo + hi) // 2
                lo, hi = (mid, hi) if off(mid) == cur else (lo, mid)
            out.append((hi, o))
            cur = o
    return first, tuple(out)


def _clock(schema: dict, lo: date, hi: date) -> pl.Expr | None:
    """_subset 一段（交易日 lo..hi，已按 _day_between 过滤）的美东墙钟：timestamp 带时区时用 _ny 的整数写法，
    区间前后各放宽一天；没有带时区的 timestamp 列（EOD、单测手写的表）为 None，视图照旧逐行换算。"""
    dt = schema.get('timestamp')
    if not isinstance(dt, pl.Datetime) or dt.time_zone is None:
        return None
    k = {"ms": 1, "us": 1000, "ns": 1_000_000}[dt.time_unit]
    a, b = (datetime.combine(d, datetime.min.time(), ZoneInfo('UTC')) for d in (lo - timedelta(days=1), hi + timedelta(days=2)))
    return _ny(span=(round(a.timestamp() * 1000) * k, round(b.timestamp() * 1000) * k, dt.time_unit))


# 视图函数的 sort=False 给惰性读用：排序挡住调用方过滤的下推，整段数据都得先排一遍，由调用方在过滤后自己排。
# where：作用在视图列上的条件（_scope），在排序之前过滤；与先在原始列上过滤再投影的行与行序相同，但交易日、到期日、钟点只算一遍。
def _view(v, keys: tuple, sort: bool, where):
    if where:
        v = v.filter(pl.all_horizontal(where))
    return v.sort(*keys) if sort else v


# ny：美东墙钟表达式（_clock 给的整数写法），None 用 _ny()；EOD 视图的时间列是 created，不用它。
def _slim_option(raw: pl.DataFrame, sort: bool = True, where=None, ny=None) -> pl.DataFrame:
    v = raw.select(
        pl.col("created").dt.date().alias("date"), _exp(), "strike",
        pl.col("right").str.slice(0, 1).alias("right"), "bid", "ask", "close", "volume", "bid_size", "ask_size",
    )
    return _view(v, ("date", "expiration", "right", "strike"), sort, where)


def _slim_stock(raw: pl.DataFrame, sort: bool = True, where=None, ny=None) -> pl.DataFrame:
    v = raw.select(pl.col("created").dt.date().alias("date"), "open", "high", "low", "close", "volume")
    return _view(v, ("date",), sort, where)


def _slim_quote(raw: pl.DataFrame, sort: bool = True, where=None, ny=None) -> pl.DataFrame:
    """盘中报价视图：timestamp 已是 America/New_York，minute 为该行的美东钟点（每行 = 该时刻最后一笔 NBBO）。"""
    ts = _ny() if ny is None else ny
    v = raw.select(
        ts.dt.date().alias("date"), ts.dt.time().alias("minute"), _exp(), "strike",
        pl.col("right").str.slice(0, 1).alias("right"), "bid", "ask", "bid_size", "ask_size",
    )
    return _view(v, ("date", "minute", "expiration", "right", "strike"), sort, where)


def _slim_oi(raw: pl.DataFrame, sort: bool = True, where=None, ny=None) -> pl.DataFrame:
    """持仓量视图：每天 06:30 ET 前后发布，反映前一交易日收盘的持仓；date 取发布日。"""
    v = raw.select(
        (_ny() if ny is None else ny).dt.date().alias("date"),
        _exp(), "strike", pl.col("right").str.slice(0, 1).alias("right"), "open_interest",
    )
    return _view(v, ("date", "expiration", "right", "strike"), sort, where)


def fetch_option_eod(client, sym, a, b, p):
    raw = client.option_history_eod(start_date=a, end_date=b, symbol=sym, expiration="*", right=p.get("right", "both"),
                                    max_dte=p.get("max_dte"), strike_range=p.get("strike_range"))
    return raw


def fetch_put_eod(client, sym, a, b, p):
    return fetch_option_eod(client, sym, a, b, {**p, "right": "put"})


def fetch_stock_eod(client, sym, a, b, p):
    return client.stock_history_eod(sym, a, b)


def fetch_index_eod(client, sym, a, b, p):
    return client.index_history_eod(sym, a, b)


def fetch_option_oi(client, sym, a, b, p):
    return client.option_history_open_interest(symbol=sym, expiration="*", start_date=a, end_date=b,
                                               right=p.get("right", "both"), max_dte=p.get("max_dte"))


def _hms(hhmm: str) -> str:
    return f'{hhmm[:2]}:{hhmm[2:]}:00'


_LOCAL = threading.local()       # 本线程当前请求被跳过的损坏片段，Downloader 在请求后取走


def take_gaps() -> list[dict]:
    gaps = getattr(_LOCAL, 'gaps', [])
    _LOCAL.gaps = []
    return gaps


def _attempt(call):
    """(响应, None)；无数据 → (None, None)；太大或服务端数据损坏 → (None, 错误)，交给上一级再拆；其它错误照常抛出。"""
    try:
        return call(), None
    except Exception as error:  # noqa: BLE001
        kind = _kind(error)
        if kind == 'nodata':
            return None, None
        if kind in ('large', 'corrupt'):
            return None, error
        raise


def _isolate(client, sym, d, p, fetch):
    """单日全链报"太大"或服务端数据损坏时逐级缩小：到期日 → 单边 → 单个行权价，原样串接各响应。
    只取 d..d+max_dte 内的到期日；单个行权价仍损坏就跳过，记进 take_gaps()，由 Downloader 写到 .gaps.json。"""
    _LOCAL.release_slot = None
    exps = client.option_list_expirations(symbol=sym)
    last = d + timedelta(days=p['max_dte']) if p.get('max_dte') else date.max
    rights = ['put', 'call'] if p.get('right', 'both') == 'both' else [p['right']]
    frames = []
    for e in exps['expiration'].cast(pl.String).str.to_date().to_list():
        if not d <= e <= last:
            continue
        df, error = _attempt(lambda: fetch(client, sym, d, p, e))
        if error is None:
            frames.append(df)
            continue
        for right in rights:
            df, error = _attempt(lambda: fetch(client, sym, d, p, e, right))
            if error is None:
                frames.append(df)
                continue
            for strike in client.option_list_strikes(symbol=sym, expiration=e)['strike'].sort().to_list():
                df, error = _attempt(lambda: fetch(client, sym, d, p, e, right, strike))
                if error is None:
                    frames.append(df)
                else:
                    _LOCAL.gaps = getattr(_LOCAL, 'gaps', []) + [
                        {'sym': sym, 'date': d.isoformat(), 'expiration': e.isoformat(), 'right': right,
                         'strike': strike, 'error': str(error).replace('\n', ' ')[:300]}]
    frames = [f for f in frames if f is not None and not f.is_empty()]
    if not frames:
        raise LookupError(f'No data found for {sym} {d} after isolating expirations')
    return pl.concat(frames)


def _single_day(fetch):
    """at-time / quote 的 expiration='*' 只接受单日（服务端：start 与 end 必须相同），Downloader 逐日调用。"""
    def run(client, sym, a, b, p):
        if a != b:
            raise ValueError(f'{fetch.__name__} 只接受单日请求：{a}..{b}')
        df, error = _attempt(lambda: fetch(client, sym, a, p, "*"))
        if error is None:
            if df is None:
                raise LookupError(f'No data found for {sym} {a}')
            return df
        return _isolate(client, sym, a, p, fetch)
    run.__name__ = fetch.__name__
    return run


def _narrow(p, expiration, right, strike) -> dict:
    """全链请求带 max_dte / strike_range；指定到期日或行权价后这两个过滤不再适用。"""
    return dict(right=right or p.get("right", "both"), strike='*' if strike is None else f'{strike:.3f}',
                max_dte=p.get("max_dte") if expiration == "*" else None,
                strike_range=p.get("strike_range") if strike is None else None)


@_single_day
def fetch_option_at_time(client, sym, d, p, expiration, right=None, strike=None):
    return client.option_at_time_quote(symbol=sym, start_date=d, end_date=d, time_of_day=_hms(p['time']),
                                       expiration=expiration, **_narrow(p, expiration, right, strike))


@_single_day
def fetch_option_quote(client, sym, d, p, expiration, right=None, strike=None):
    return client.option_history_quote(symbol=sym, expiration=expiration, date=d, interval=p['interval'],
                                       start_time=_hms(p['start']), end_time=_hms(p['end']),
                                       **_narrow(p, expiration, right, strike))


ENDPOINTS = {"option-eod": fetch_option_eod, "put-eod": fetch_put_eod, "stock-eod": fetch_stock_eod,
             "index-eod": fetch_index_eod,
             "events": fetch_option_eod, "option-oi": fetch_option_oi, "option-at-time": fetch_option_at_time,
             "option-quote": fetch_option_quote}
DROP_RETRIES, DROP_PAUSE = 10, 1.0   # 断流（_kind 'dropped'）另给的快速重发次数与间隔，用完再按瞬时错误退避
# 会话失效（_kind 'session'）的重试间隔，不走指数退避。2026-10-11 实测会话失效后 5+10+20+40 秒的退避
# 占了两个槽约 27% 的时间：短暂失效隔几秒就好，真失效等多久都没用，早点失败让 run.py 重新登录更省。
SESSION_PAUSE = 3
MAX_DAYS = {"stock-eod": 365, "index-eod": 365}   # 单次请求最多跨的日历天数（服务端限制；实测 stock EOD 365 天）
# 标的日线（股票、指数）：没有到期日 / 行权价 / right，文件按自然年。帐号的股票、指数订阅都是 FREE（2026-10-16 探针）。
UNDERLYING = {"stock-eod", "index-eod"}
# 执行者（网络线程 / 盘中子进程）数 = 请求槽数 × OVERSUB。收完响应流就放槽（_stream_received），解码、拼接、写分片
# 都在槽外做；执行者只有槽数那么多时，它解码的这段时间槽是空的。2026-10-16 实测 RUTW 1m dte45 一天：收流 22.6s、
# 解码 9.5s，槽空着约 30%。多一倍执行者，槽外的工作由另一个执行者顶上，在途请求数仍由 request_slot 的 N 个槽封顶。
OVERSUB = 2
# 逐日请求、按月成文件的盘中端点：每天一个 .parts 分片，月末流式拼接，内存只装一天。
DAILY = {"option-at-time", "option-quote"}
INTRADAY = DAILY | {"option-oi"}   # 时间列是 timestamp，不是 EOD 的 created
# 默认切块：stock-eod 一年一请求（贴近 365 天上限）；期权按月，与 data.py、sellput/options.py 的缓存名兼容。
DEFAULT_CHUNK = {"stock-eod": "year", "index-eod": "year"}


# ------------------------------------------------------------------ 任务

# 研究视图只在读取时投影，绝不用于写入原始缓存。
TRANSFORMS = {'option-eod': _slim_option, 'put-eod': lambda raw, sort=True, where=None, ny=None: _slim_option(raw, sort, where).drop('right'),
              'stock-eod': _slim_stock, 'index-eod': _slim_stock, 'events': _slim_option, 'option-oi': _slim_oi,
              'option-at-time': _slim_quote, 'option-quote': _slim_quote}
_OPTION_SCHEMA = {'date': pl.Date, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String, 'bid': pl.Float64,
                  'ask': pl.Float64, 'close': pl.Float64, 'volume': pl.Int64, 'bid_size': pl.Int64, 'ask_size': pl.Int64}
_QUOTE_SCHEMA = {'date': pl.Date, 'minute': pl.Time, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String,
                 'bid': pl.Float64, 'ask': pl.Float64, 'bid_size': pl.Int64, 'ask_size': pl.Int64}
SCHEMAS = {'option-eod': _OPTION_SCHEMA, 'put-eod': {k: v for k, v in _OPTION_SCHEMA.items() if k != 'right'},
           'stock-eod': {'date': pl.Date, 'open': pl.Float64, 'high': pl.Float64, 'low': pl.Float64,
                         'close': pl.Float64, 'volume': pl.Int64},
           'index-eod': {'date': pl.Date, 'open': pl.Float64, 'high': pl.Float64, 'low': pl.Float64,
                         'close': pl.Float64, 'volume': pl.Int64},
           'option-oi': {'date': pl.Date, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String,
                         'open_interest': pl.Int64},
           'option-at-time': _QUOTE_SCHEMA, 'option-quote': _QUOTE_SCHEMA}


def research_view(raw, endpoint='option-eod', sort: bool = True, where=None, ny=None):
    """按需生成研究列；支持 DataFrame/LazyFrame，不修改文件或输入。sort=False 不排序（惰性读，调用方过滤后自己排）。
    where：视图列上的条件列表（排序前过滤）。ny：盘中端点的美东墙钟表达式（_clock），None 逐行换算时区。"""
    view = TRANSFORMS[endpoint](raw, sort, where, ny)
    return view.cast(SCHEMAS['option-eod' if endpoint == 'events' else endpoint])


def _day(endpoint: str) -> pl.Expr:
    """原始响应的交易日：EOD 用 created，盘中端点用 timestamp（美东）。"""
    if endpoint in INTRADAY:
        return _ny().dt.date()
    return pl.col('created').dt.date()


def _day_between(endpoint: str, lo: date, hi: date, schema) -> pl.Expr:
    """与 _day(endpoint).is_between(lo, hi) 逐行等价，但写成时间列对零点的上下界：先取 .dt.date() 再比较时读文件用不上
    行组的 min / max 统计（SPY 1 分钟报价一个月 149 个行组，单日全列扫描 0.015 s → 0.008 s，2026-10-09 polars 1.44.2）。
    零点按 _day 的口径取（盘中端点美东，EOD 用列自己的时区），再换成列的时区，比较不会因时区不同报错；
    原始文件都是 Datetime(ms, America/New_York)（2026-10-09 查遍 2,065 个），不带时区的列（单测构造的）退回 _day。"""
    name = 'timestamp' if endpoint in INTRADAY else 'created'
    tz = getattr(schema.get(name), 'time_zone', None)
    if tz is None:
        return _day(endpoint).is_between(lo, hi)
    ref, own = ZoneInfo('America/New_York' if endpoint in INTRADAY else tz), ZoneInfo(tz)
    a, b = (datetime.combine(d, datetime.min.time(), ref).astimezone(own) for d in (lo, hi + timedelta(days=1)))
    return (pl.col(name) >= a) & (pl.col(name) < b)


def read_eod(path: Path, endpoint='option-eod') -> pl.DataFrame:
    return research_view(pl.read_parquet(path), endpoint)


def scan_eod(path, endpoint='option-eod') -> pl.LazyFrame:
    return research_view(pl.scan_parquet(path), endpoint)


_SCHEMAS: dict[tuple, dict] = {}     # (路径, mtime_ns, 大小) → parquet schema；文件被原子替换后 mtime 变，自然失效


def _schema(path: Path) -> dict:
    """memo 的 read_parquet_schema：load_range 每个月块都把同目录文件过一遍（_sources → _is_raw），
    不 memo 时 SOXL put 2020-10..2026-09 一次加载 1.69 s，memo 后 0.50 s（2026-10-09）。"""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _SCHEMAS:
        _SCHEMAS[key] = dict(pl.read_parquet_schema(path))
    return _SCHEMAS[key]


_FINGERPRINTS: dict[tuple, str] = {}     # (路径, mtime_ns, 大小) → fingerprint()


def fingerprint(path: Path) -> str:
    """文件内容的指纹，给派生缓存判断失效用（不看修改时间：从 HF 下载、同步、touch、硬链接都不改内容，缓存照样命中）。
    parquet 取"大小 + footer"的 blake2b：footer 里有每个行组每列的压缩后字节数、行数和 min / max，内容一改几乎必然变；
    其它文件（.nodata、水位 json）哈希整个内容。读 footer 每个文件约 40 µs（QQQ 164 个文件 6 ms，#114），
    按 (路径, mtime_ns, 大小) 在进程内 memo。"""
    st = os.stat(path)
    key = (str(path), st.st_mtime_ns, st.st_size)
    h = _FINGERPRINTS.get(key)
    if h is None:
        with open(path, 'rb') as f:
            body = None
            if st.st_size >= 12 and str(path).endswith('.parquet'):
                f.seek(-8, 2)
                tail = f.read(8)
                n = int.from_bytes(tail[:4], 'little')
                if tail[4:] == b'PAR1' and n + 12 <= st.st_size:
                    f.seek(-8 - n, 2)
                    body = f.read(n)
            if body is None:
                f.seek(0)
                body = f.read()
        h = _FINGERPRINTS[key] = hashlib.blake2b(st.st_size.to_bytes(8, 'little') + body, digest_size=16).hexdigest()
    return h


def _is_raw(path: Path) -> bool:
    """SDK 原始响应：EOD 带 created，盘中端点带 timestamp；旧 slim 快照两者都没有。"""
    try:
        schema = _schema(path)
        return 'created' in schema or 'timestamp' in schema
    except (OSError, pl.exceptions.PolarsError):
        return False


# 落盘一律 zstd level 19（用户 2026-10-08 指定）：比 polars 默认的 zstd 小约 13%，写 100 万行约多 1.5 秒，不改变数据。
PARQUET = dict(compression='zstd', compression_level=19)
# 续传分片是临时文件，月文件写成后删除：用 zstd 1，压缩不占下载子进程的 CPU（SDK 解码已经吃满一个核）。
PART = dict(compression='zstd', compression_level=1)


def _atomic_parquet(df: pl.DataFrame | pl.LazyFrame, path: Path, compression: dict = PARQUET):
    """LazyFrame 流式写出（盘中月文件由逐日分片拼成，不整月装进内存），保持行序。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    try:
        if isinstance(df, pl.LazyFrame):
            df.sink_parquet(tmp, maintain_order=True, **compression)
        else:
            df.write_parquet(tmp, **compression)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _rows(df: pl.DataFrame | pl.LazyFrame | None) -> int:
    if df is None:
        return 0
    return df.select(pl.len()).collect().item() if isinstance(df, pl.LazyFrame) else df.height


def _atomic_json(data: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.json.tmp')
    try:
        tmp.write_text(json.dumps(data, sort_keys=True), encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _norm(params: dict) -> dict:
    """任务身份只看影响数据的参数：None 与 right=both 是默认值，各入口写法不同但数据相同。"""
    return {k: v for k, v in sorted(params.items()) if v is not None and not (k == 'right' and v == 'both')}


@dataclass
class Job:
    endpoint: str
    sym: str
    a: date
    b: date
    path: Path                     # 目标 parquet（整块）
    params: dict = field(default_factory=dict)
    partial: bool = False          # 区间还没走完：存 _partial，下次从水位后补齐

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
        return {'storage': 'sdk-raw-v1', 'endpoint': self.endpoint, 'sym': self.sym,
                'start': self.a.isoformat(), 'params': _norm(self.params)}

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
            recorded = {**state['identity'], 'params': _norm(state['identity']['params'])}
            if recorded != self.identity() or not self.a <= through <= self.b:
                return None
            if state['rows']:
                if not _is_raw(self.partial_path):
                    return None
                rows = pl.scan_parquet(self.partial_path).select(pl.len()).collect().item()
                if rows != state['rows']:
                    return None
            return state
        except (OSError, ValueError, KeyError, TypeError, pl.exceptions.PolarsError):
            return None

    def done(self) -> bool:
        """已缓存：文件存在且不是残缺的（旧下载器非原子写入，崩溃时会留下 0 字节文件）。"""
        if not self.partial:
            if self.nodata.exists():
                return True
            return _is_raw(self.path)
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


def _intraday_kind(endpoint: str, params: dict) -> str:
    """盘中文件名里区分数据身份的部分：interval、时间窗、时点、行权价段、单边，都要能从文件名读回（_parse_name）。"""
    if endpoint == 'option-oi':
        kind = 'oi'
    elif endpoint == 'option-at-time':
        kind = f"at{params['time']}"
    else:
        kind = f"quote_{params['interval']}_{params['start']}-{params['end']}"
    sr = f"_sr{params['strike_range']}" if params.get('strike_range') else ''
    rt = '' if params.get('right', 'both') == 'both' else f"_{params['right']}"
    return f'{kind}{sr}{rt}'


def root_of(endpoint: str, params: dict | None = None, cache: Path | None = None) -> Path:
    """数据根：显式给了 cache 就用它；否则 hive 端点用 data/extra（EXTRA），其余用 data/theta/raw（THETA）。"""
    if cache is not None:
        return cache
    return EXTRA if hive.dataset_of(endpoint, params) else CACHE


def _folder(endpoint: str, params: dict, cache: Path, sym: str, a: date) -> Path:
    """块文件所在目录：hive 端点是 a 所在月的分区，其余是 <cache>/<SYM>/。"""
    ds = hive.dataset_of(endpoint, params)
    return hive.month_dir(cache, ds, sym, a.year, a.month) if ds else cache / sym


def _root(job: 'Job') -> Path:
    """由 Job.path 反推数据根（_folder 的逆）。"""
    return job.path.parents[4] if hive.dataset_of(job.endpoint, job.params) else job.path.parents[1]


def plan_series(endpoint, syms, start, end, chunk, params, cache: Path | None = None,
                first: date | None = None) -> list[Job]:
    """option-eod / stock-eod：每个标的按块生成任务。option-eod 按月的文件名与 data.py 缓存兼容。
    first 是订阅档的历史起点，默认取当前档位 FIRST。
    hive 端点（hive.dataset_of）只下整月、直接写进月分区：起点取整到月初，未走完的当月与被 --end 截断的月不下
    （不产生区间文件、_partial），分区里只有整月文件（#113 第十节，用户 2026-10-23）。"""
    cache = root_of(endpoint, params, cache)
    to_hive = hive.dataset_of(endpoint, params) is not None
    today_cut = last_complete_day()
    end = min(end, today_cut)
    first = first or FIRST
    if to_hive:
        chunk = 'month'
        start = _chunk_start(max(start, first), 'month')
    jobs = []
    for sym in syms:
        for a, b in _chunks(start if to_hive else max(start, first), end, chunk):
            nominal_end = _chunk_end(a, chunk)
            if to_hive and b != nominal_end:
                continue
            partial = b < nominal_end and b >= today_cut      # 被"今天"截断：存 _partial，下次补齐
            whole = b == nominal_end or partial               # 被 --end 截断的块不是整块，文件名写明区间
            if endpoint == "option-eod":
                sr = f"_sr{params['strike_range']}" if params.get("strike_range") else ""
                rt = "" if params.get("right", "both") == "both" else f"_{params['right']}"
                name = f"{sym}_eod{sr}{rt}_dte{params.get('max_dte')}_{_tag(a, b, chunk, whole)}.parquet"
            elif endpoint == "put-eod":
                name = f"{sym}_put_eod_dte{params.get('max_dte')}_{_tag(a, b, chunk, whole)}.parquet"
            elif endpoint in INTRADAY:
                name = f"{sym}_{_intraday_kind(endpoint, params)}_dte{params.get('max_dte')}_{_tag(a, b, chunk, whole)}.parquet"
            else:
                # 当年水位变化不能改变文件身份，否则每天都从年初重下。
                kind = 'index' if endpoint == 'index-eod' else 'stock'
                name = f"{sym}_{kind}_eod_{_tag(a, nominal_end if partial else b, chunk, whole)}.parquet"
            jobs.append(Job(endpoint, sym, a, b, _folder(endpoint, params, cache, sym, a) / name, params, partial=partial))
    return jobs


def _chunk_end(a: date, chunk: str) -> date:
    for _, b in _chunks(a, a + timedelta(days=400), chunk):
        return b


def _chunk_start(d: date, chunk: str) -> date:
    if chunk == "day":
        return d
    if chunk == "week":
        return d - timedelta(days=d.weekday())
    step = {"month": 1, "quarter": 3, "year": 12}[chunk]
    return date(d.year, (d.month - 1) // step * step + 1, 1)


def plan_events(file: Path, params, out: Path) -> list[Job]:
    if not file.exists():
        raise SystemExit(f"事件文件不存在：{file}（财报事件可用 download/earn.py 生成）")
    ev = pl.read_parquet(file) if file.suffix == ".parquet" else pl.read_csv(file, try_parse_dates=True)
    ev = ev.filter(pl.col("exit") <= last_complete_day())
    return [Job("events", r["sym"], r["entry"], r["exit"], out / f"{r['sym']}_{r['entry']:%Y%m%d}.parquet", params)
            for r in ev.iter_rows(named=True)]


# ------------------------------------------------------------------ 读取时复用原始超集（不落盘）
# 同一标的目录里已有原始超集时，读取侧按需筛选行并生成研究视图，不写目标块：
#   max_dte 大的 ⊇ 小的（服务端按 (expiration - date) 天数 ≤ max_dte 过滤，含等号），call+put ⊇ 单边，
#   覆盖目标区间的块 ⊇ 其中任意日期段（年文件、按调用区间命名的旧文件都算）。strike_range 依赖每日 ATM，不参与推导。
# 2026-09-30 对照 138 个月的真实下载：dte50→put dte45 113 个月、put dte45→dte16 25 个月全部逐值相等。

_RIGHTS = {'both': frozenset('CP'), 'put': frozenset('P'), 'call': frozenset('C')}
_SORT = {'option-eod': ['date', 'expiration', 'right', 'strike'], 'put-eod': ['date', 'expiration', 'strike'],
         'stock-eod': ['date'], 'index-eod': ['date'], 'option-oi': ['date', 'expiration', 'right', 'strike'],
         'option-at-time': ['date', 'minute', 'expiration', 'right', 'strike'],
         'option-quote': ['date', 'minute', 'expiration', 'right', 'strike']}


def _tag_span(tag: str) -> tuple[date, date]:
    if len(tag) == 6:
        a = date(int(tag[:4]), int(tag[4:]), 1)
        return a, _chunk_end(a, 'month')
    return datetime.strptime(tag[:8], '%Y%m%d').date(), datetime.strptime(tag[9:], '%Y%m%d').date()


@lru_cache(maxsize=None)
def _parse_name(sym: str, stem: str):
    """文件名 → (端点, 参数, 区间, 是否 _partial)；不是本下载器的命名返回 None。命名规则见 plan_series。
    纯函数、按 (标的, 文件名) memo：返回的 params 是共享的，调用方不要原地改。"""
    tag = r'(?P<tag>\d{6}|\d{8}_\d{8})(?P<partial>_partial)?'
    s = re.escape(sym)
    tail = rf'(?:_sr(?P<sr>\d+))?(?:_(?P<right>call|put))?_dte(?P<dte>\d+|None)_{tag}'
    for endpoint, pattern in (('stock-eod', rf'{s}_stock_eod_{tag}'), ('index-eod', rf'{s}_index_eod_{tag}'),
                              ('put-eod', rf'{s}_put_eod_dte(?P<dte>\d+|None)_{tag}'),
                              ('option-eod', rf'{s}_eod{tail}'),
                              ('option-oi', rf'{s}_oi{tail}'),
                              ('option-at-time', rf'{s}_at(?P<time>\d{{4}}){tail}'),
                              ('option-quote', rf'{s}_quote_(?P<interval>\w+?)_(?P<start>\d{{4}})-(?P<end>\d{{4}}){tail}')):
        m = re.fullmatch(pattern, stem)
        if m:
            break
    else:
        return None
    g = m.groupdict()
    params = {}
    if endpoint not in UNDERLYING:
        params['max_dte'] = None if g['dte'] == 'None' else int(g['dte'])
    if endpoint not in UNDERLYING | {'put-eod'}:
        params.update(right=g['right'] or 'both', strike_range=int(g['sr']) if g['sr'] else None)
    params.update({k: g[k] for k in ('time', 'interval', 'start', 'end') if g.get(k)})
    return endpoint, params, _tag_span(g['tag']), bool(g['partial'])


def _rights(endpoint: str, params: dict) -> frozenset:
    return frozenset('P') if endpoint == 'put-eod' else _RIGHTS[params.get('right') or 'both']


def _superset(endpoint: str, params: dict, job: Job) -> bool:
    if endpoint == job.endpoint and _norm(params) == _norm(job.params):
        return True
    if job.endpoint in UNDERLYING or endpoint in UNDERLYING:
        return job.endpoint == endpoint
    if job.endpoint in INTRADAY or endpoint in INTRADAY:
        # 盘中：同端点、同 interval / 时点、同行权价段；max_dte 大的 ⊇ 小的，call+put ⊇ 单边，长时间窗 ⊇ 短时间窗。
        if endpoint != job.endpoint or params.get('strike_range') != job.params.get('strike_range'):
            return False
        if any(params.get(k) != job.params.get(k) for k in ('time', 'interval')):
            return False
        if endpoint == 'option-quote' and not (params['start'] <= job.params['start'] and job.params['end'] <= params['end']):
            return False
        want, have = job.params.get('max_dte'), params.get('max_dte')
        return _rights(job.endpoint, job.params) <= _rights(endpoint, params) and (
            have is None or (want is not None and want <= have))
    if job.endpoint not in ('option-eod', 'put-eod') or params.get('strike_range') or job.params.get('strike_range'):
        return False
    want, have = job.params.get('max_dte'), params.get('max_dte')
    return _rights(job.endpoint, job.params) <= _rights(endpoint, params) and (
        have is None or (want is not None and want <= have))


def _sources(job: Job) -> list[tuple[date, date, Path | None]]:
    """能推出 job 的已完成数据段：(起, 止, parquet 路径；None 表示该段确认无数据)。
    hive 端点读同一数据根下该标的与 [job.a, job.b] 相交的月分区；其余读 <根>/<SYM>/。"""
    out = []
    if job.endpoint not in _SORT:
        return out
    ds = hive.dataset_of(job.endpoint, job.params)
    folders = hive.dirs(ds, job.sym, _root(job), job.a, job.b) if ds else [job.path.parent]
    # 逐项只用文件名字符串（os.scandir），命中的才建 Path：旧路径目录有六七百项，pathlib 的 iterdir / suffix / stem
    # 占这里一大半（QQQ 一天的任务 4.6 ms/次，冷回测每单、每个快照月都要调，#114 第 2 轮）
    for f in folders:
        try:
            with os.scandir(f) as it:
                names = [e.name for e in it]
        except OSError:                                  # 目录不存在
            continue
        for name in names:
            if name.endswith('.parquet'):
                stem, nodata = name[:-8], False
            elif name.endswith('.nodata'):
                stem, nodata = name[:-7], True
            else:
                continue
            parsed = _parse_name(job.sym, stem)
            if not parsed or not _superset(parsed[0], parsed[1], job):
                continue
            endpoint, params, (a, b), partial = parsed
            p = f / name
            if nodata:
                if not partial:
                    out.append((a, b, None))
            elif not partial and _is_raw(p):
                out.append((a, b, p))
            elif partial:
                # _partial 只信水位以内的日期；水位文件记录的身份必须与文件名推出的参数一致。
                source = Job(endpoint, job.sym, a, date.max, f / (stem[:-len('_partial')] + '.parquet'), params, True)
                state = _coverage(source)
                if state:
                    out.append((a, date.fromisoformat(state['through']), p if state['rows'] else None))
    return out


_COVERAGE: dict = {}     # (_partial 路径, 水位文件与 _partial 的 (mtime_ns, 大小)) → coverage()；任一被改写，键就变


def _stamp(p: Path):
    try:
        s = p.stat()
    except OSError:
        return None
    return s.st_mtime_ns, s.st_size


def _coverage(source: Job):
    """= source.coverage()，按两个文件的 (mtime_ns, 大小) 在进程内 memo：_sources 每次都要看所有 _partial 的水位，
    不 memo 时每个都读一次 json、数一次 parquet 行数（约 1 ms）。返回值共享，不要原地改。"""
    k = (str(source.partial_path), _stamp(source.progress), _stamp(source.partial_path))
    if k not in _COVERAGE:
        _COVERAGE[k] = source.coverage()
    return _COVERAGE[k]


def _cover(sources, a: date, b: date):
    """从 a 起贪心拼接数据段，返回 (连续覆盖到的最后一天, [(本段负责的起, 止, 路径)])。
    各段只负责互不重叠的日期，源文件彼此重叠也不会重复取行。周末没有 EOD，空隙只含周末时直接跨过。"""
    cursor, used = a, []
    while cursor <= b:
        best = max((s for s in sources if s[0] <= cursor <= s[1]), key=lambda s: s[1], default=None)
        if best is None:
            nxt = min((s[0] for s in sources if s[0] > cursor), default=None)
            if nxt is None or not _weekend_only(cursor, min(nxt, b + timedelta(days=1)) - timedelta(days=1)):
                break
            cursor = nxt
            continue
        used.append((cursor, min(best[1], b), best[2]))
        cursor = best[1] + timedelta(days=1)
    return min(cursor - timedelta(days=1), b), used


def _weekend_only(a: date, b: date) -> bool:
    return a <= b and (b - a).days < 7 and all((a + timedelta(days=i)).weekday() >= 5 for i in range((b - a).days + 1))


def _scope(job: Job, day: pl.Expr, exp: pl.Expr, right: pl.Expr, clock: pl.Expr) -> list[pl.Expr]:
    """job 的口径条件（dte ≤ max_dte、单边、盘中时间窗），列由调用方给：原始列上的表达式或视图里已算好的列。"""
    cond = []
    if job.endpoint not in UNDERLYING:
        if job.params.get('max_dte') is not None:
            cond.append((exp - day).dt.total_days() <= job.params['max_dte'])
        cond.append(right.is_in(sorted(_rights(job.endpoint, job.params))))
    if job.endpoint == 'option-quote':
        cond.append(clock.is_between(datetime.strptime(job.params['start'], '%H%M').time(),
                                     datetime.strptime(job.params['end'], '%H%M').time()))
    return cond


def _subset(job: Job, used, raw: bool = False, lazy: bool = False):
    """原始响应只读；所有过滤/投影仅用于本次返回值。
    研究视图在 collect 之前接上，只读视图要的列（原始文件的供应商列不再整列读进内存）；
    lazy=True 返回 LazyFrame，调用方再接自己的过滤后 collect，过滤条件下推到读文件这一步，内存只随结果行数增长。"""
    frames = []
    for lo, hi, path in used:
        if path is None:
            continue
        schema = _schema(path)
        df = pl.scan_parquet(path).filter(_day_between(job.endpoint, lo, hi, schema))
        if raw:
            cond = _scope(job, _day(job.endpoint), _exp(), pl.col('right').str.slice(0, 1), _ny().dt.time())
            frames.append(df.filter(pl.all_horizontal(cond)) if cond else df)
        else:
            # 口径条件接在视图之后、用视图的列：交易日、到期日、钟点只算一遍（在原始列上过滤再投影要各算两遍，#114）
            cond = _scope(job, pl.col('date'), pl.col('expiration'), pl.col('right'), pl.col('minute'))
            frames.append(research_view(df, job.endpoint, sort=not lazy, where=cond, ny=_clock(schema, lo, hi)))
    if not frames:
        return None
    if lazy:
        return pl.concat(frames)                            # 不排序：调用方过滤后按自己的键排
    df = pl.concat([f.collect() for f in frames])          # 逐段 collect，峰值只有一段
    return df if raw else df.sort(_SORT[job.endpoint])


def derivable(job: Job) -> date | None:
    """只判断不写文件：本地超集能从块起点连续覆盖到哪天；没有可用来源返回 None。供 --plan 预告。"""
    try:
        sources = _sources(job)
        through = _cover(sources, job.a, job.b)[0] if sources else None
    except (OSError, pl.exceptions.PolarsError):
        return None
    return through if through is not None and through >= job.a else None


def derive(job: Job, log=None) -> int | None:
    """旧入口保留为无操作：禁止把读取视图写入原始数据目录。"""
    return None


def _store(job: Job, df: pl.DataFrame | pl.LazyFrame | None, through: date):
    """整块写 parquet 或 .nodata；_partial 写数据与水位（through 之前的日期都已确认）。"""
    job.path.parent.mkdir(parents=True, exist_ok=True)
    rows = _rows(df)
    if rows:
        _atomic_parquet(df, job.out)
        job.nodata.unlink(missing_ok=True)
    elif not job.partial:
        job.nodata.touch()
    if job.partial:
        if not rows:
            job.partial_path.unlink(missing_ok=True)
        _atomic_json({'identity': job.identity(), 'through': through.isoformat(), 'rows': rows}, job.progress)
    else:
        job.partial_path.unlink(missing_ok=True)
        job.progress.unlink(missing_ok=True)
    return rows


def _store_gaps(job: Job):
    """把各日分片记录的损坏片段汇总到 <块>.gaps.json（与 .nodata 一样是覆盖说明，不是数据）；当期块续传时并入旧记录。"""
    path = job.path.with_suffix('.gaps.json')
    old = json.loads(path.read_text(encoding='utf-8'))['gaps'] if job.partial and path.exists() else []
    new = [g for f in sorted(job.partdir.glob('*.gaps.json')) for g in json.loads(f.read_text(encoding='utf-8'))['gaps']] \
        if job.partdir.exists() else []
    if old or new:
        _atomic_json({'gaps': old + new}, path)
    elif not job.partial:
        path.unlink(missing_ok=True)


# ------------------------------------------------------------------ 执行

_CHILD_CLIENT = None


def _fetch_days_in_child(job, start, end, factory, rpm, retries, request_lock, slots):
    """子进程里逐日下载一个盘中月块 start..end 的分片，只回传计数：分片已在磁盘上，不经进程间传 DataFrame。
    子进程只有一个线程，但要按父进程的槽数抢锁，否则所有子进程都挤在 0 号槽上串行。
    同一子进程复用一个沿用父进程会话的 client；进程池随每次 Downloader.run 结束，重新登录后不会用到旧会话。"""
    global REQUEST_LOCK, _CHILD_CLIENT
    REQUEST_LOCK = request_lock
    if _CHILD_CLIENT is None:
        _CHILD_CLIENT = factory()
    dl = Downloader(_CHILD_CLIENT, rpm=rpm, retries=retries, log=lambda s: print(s, flush=True), slots=slots)
    try:
        dl._fetch_days(job, start, end)
    except Exception as error:  # noqa: BLE001
        # gRPC 异常不一定能 pickle 回父进程；保留类型名与正文，父进程的 _kind 照样能分类。
        code = getattr(error, 'code', None)
        code = code() if callable(code) else code
        raise RuntimeError(f'{type(error).__name__} {code} {error}') from None
    return {k: getattr(dl, k) for k in ('requests', 'retried', 'resumed_parts', 'skipped')}, dl.timings


class Downloader:
    """slots 个网络线程共用一个 SDK client（gRPC channel 线程安全）；计数、limits、timings 都在锁内修改。
    SDK 原本在 Python 里逐值解码（约 4 万行/秒），make_client 已换成 thetadecode（约 80 万行/秒），瓶颈回到网络。
    给了 client_factory（通常是 SharedSession）时，盘中逐日端点改由 slots 个 spawn 子进程下载，子进程沿用父进程的登录会话，
    跨进程请求槽照常互斥。"""

    def __init__(self, client, rpm: float = DEFAULT_RPM, retries: int = 4, log=print, derive: bool = False,
                 slots: int | None = None, client_factory=None):
        _request_gap(rpm)  # 校验在任何网络调用前执行。
        if retries < 0:
            raise ValueError('retries 不能为负数')
        slots = SLOTS if slots is None else slots
        if not isinstance(slots, int) or slots < 1:
            raise ValueError('slots 必须至少为 1')
        self.client, self.rpm, self.retries, self.log, self.slots = client, rpm, retries, log, slots
        self.client_factory, self._processes = client_factory, None
        self.limits = {}
        self.requests = self.retried = self.resumed_parts = self.derived = self.skipped = 0
        self.timings = dict(wait_seconds=0.0, request_seconds=0.0, transform_seconds=0.0, write_seconds=0.0)
        self._lock = threading.Lock()

    def _add(self, name, n=1):
        with self._lock:
            setattr(self, name, getattr(self, name) + n)

    @contextmanager
    def _measure(self, stage):
        started = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self.timings[stage] += time.monotonic() - started

    def _call(self, job: Job, a: date, b: date, checkpoint=False) -> pl.DataFrame | None:
        part = job.partdir / f'{a:%Y%m%d}_{b:%Y%m%d}.parquet'
        if checkpoint:
            if part.with_suffix('.nodata').exists():
                self._add('resumed_parts')
                return None
            if part.exists():
                try:
                    df = pl.read_parquet(part)
                    self._add('resumed_parts')
                    return df
                except (OSError, pl.exceptions.PolarsError):
                    pass
        key = (job.endpoint, job.sym, json.dumps(job.params, sort_keys=True))
        with self._lock:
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
        # 区间只含周末（常见于周一前补水位）：EOD 只在交易日生成，不发请求。
        attempts = 0 if _weekend_only(a, b) else self.retries + 1
        if not attempts:
            self._add('skipped')
            df = None
        attempt = drops = 0
        while attempt < attempts:
            try:
                queued = time.monotonic()
                with request_slot(self.rpm, self.slots):
                    with self._lock:
                        self.timings['wait_seconds'] += time.monotonic() - queued
                        self.requests += 1
                    take_gaps()
                    with self._measure('request_seconds'):
                        raw = ENDPOINTS[job.endpoint](self.client, job.sym, a, b, job.params)
                # 原始 SDK 响应：不选列、不改类型、不排序、不去重。
                df = raw if not raw.is_empty() else None
                break
            except Exception as e:  # noqa: BLE001
                kind = _kind(e)
                if kind == 'nodata':
                    df = None
                    break
                if kind == 'large' and a < b:
                    mid = a + (b - a) // 2
                    with self._lock:
                        self.limits[key] = (mid - a).days + 1
                    self.log(f'  split {job.sym} {a}..{b}')
                    frames = [self._call(job, a, mid, True), self._call(job, mid + timedelta(days=1), b, True)]
                    frames = [p for p in frames if p is not None and not p.is_empty()]
                    return pl.concat(frames) if frames else None
                if kind == 'dropped' and drops < DROP_RETRIES:
                    drops += 1
                    self._add('retried')
                    self.log(f'  reconnect {job.sym} {a}..{b}（第 {drops} 次断流）')
                    time.sleep(DROP_PAUSE)
                    continue
                if kind in ('transient', 'session', 'dropped') and attempt < self.retries:
                    delay = SESSION_PAUSE if kind == 'session' else min(60, 5 * 2 ** attempt)
                    attempt += 1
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
                    self._add('retried')
                    self.log(f'  retry {job.sym} {a}..{b} in {delay}s ({kind}): {str(e)[:100]}')
                    time.sleep(delay)
                    continue
                raise
        gaps = take_gaps()
        if gaps:
            self.log(f'  GAP {job.sym} {a}: 跳过 {len(gaps)} 个服务端损坏的行权价，记入 .gaps.json')
        if checkpoint:
            part.parent.mkdir(parents=True, exist_ok=True)
            if gaps:
                _atomic_json({'gaps': gaps}, part.with_suffix('.gaps.json'))
            if df is None:
                part.with_suffix('.nodata').touch()
            else:
                _atomic_parquet(df, part, PART)
        elif gaps:
            raise RuntimeError(f'{job.endpoint} 不分片时不能跳过损坏片段：{gaps[:1]}')
        return df

    def _fetch_days(self, job, start, end=None):
        """盘中端点逐日请求，每天落一个 .parts 分片（已有的分片跳过）。"""
        d = start
        while d <= (end or job.b):
            part = job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet'
            if (part.exists() and _is_raw(part)) or part.with_suffix('.nodata').exists():
                self._add('resumed_parts')
            else:
                self._call(job, d, d, checkpoint=True)
            d += timedelta(days=1)

    def _daily(self, job, start) -> list[pl.LazyFrame]:
        """下载缺的日分片，返回按日期排好的分片扫描，不把整月装进内存。"""
        if self._processes is None:
            self._fetch_days(job, start)
        else:
            # 每天一个子进程任务：进程池按提交顺序领取，最后一个月块的日子也会分到两个进程，批尾不空一个槽。
            # 实测按月块分给子进程时，SDK 请求时间只有墙钟 × 槽数的 92–93%，空的就是批尾只剩一个月块的时候。
            futures = [self._processes.submit(_fetch_days_in_child, job, d, d, self.client_factory, self.rpm,
                                              self.retries, REQUEST_LOCK, self.slots)
                       for d in (start + timedelta(days=i) for i in range((job.b - start).days + 1))]
            error = None
            for future in futures:
                try:
                    counts, timings = future.result()
                except Exception as e:  # noqa: BLE001  取消还没开始的日子（会话失效时它们必然再错），抛第一个错误
                    error = error or e
                    for rest in futures:
                        rest.cancel()
                    continue
                with self._lock:
                    for name, n in counts.items():
                        setattr(self, name, getattr(self, name) + n)
                    for stage, seconds in timings.items():
                        self.timings[stage] += seconds
            if error is not None:
                raise error
        days, d = [], start
        while d <= job.b:
            part = job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet'
            if part.exists():
                days.append(pl.scan_parquet(part))
            d += timedelta(days=1)
        return days

    def _prepare(self, job):
        start, frames = job.a, []
        daily = job.endpoint in DAILY
        state = job.coverage()
        if state:
            through = date.fromisoformat(state['through'])
            if state['rows']:
                frames.append(pl.scan_parquet(job.partial_path) if daily else pl.read_parquet(job.partial_path))
            start = through + timedelta(days=1)
        if daily:
            frames += self._daily(job, start) if start <= job.b else []
            return pl.concat(frames) if frames else None
        if start <= job.b:
            df = self._call(job, start, job.b)
            if df is not None and not df.is_empty():
                frames.append(df)
        if not frames:
            return None
        return pl.concat(frames)    # 类型改变必须报错，不能静默重写供应商类型

    def _finish(self, job, df, t0):
        with self._measure('write_seconds'):
            return self._save(job, df, t0)

    def _save(self, job, df, t0):
        rows = _store(job, df, job.b)
        _store_gaps(job)
        # 只清理本任务的成功分片；失败时保留用于下次恢复。
        if job.partdir.exists():
            for p in job.partdir.iterdir():
                if p.suffix in ('.parquet', '.nodata', '.json'):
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
        self.log(f'{len(unique)} 块，已缓存 {stats["cached"]}，待下 {len(todo)}（网络并发={self.slots}，流水线={workers}）')
        t0 = time.monotonic()
        before = self.requests, self.retried, self.resumed_parts, self.derived, self.skipped
        timing_before = self.timings.copy()
        mutex = threading.Lock()
        queue = iter(todo)
        taken = [0]
        stop = threading.Event()
        inflight = threading.BoundedSemaphore(workers)   # 已下载、待写盘的结果数上限，控制内存
        def failure(job, error):
            with mutex:
                stats['fail'].append((job.sym, job.a, job.b, f'{type(error).__name__} {str(error)[:200]}'))
            self.log(f'FAIL {job.sym} {job.a}..{job.b} {_kind(error)}: {str(error)[:160]}')
        def written(job, future):
            inflight.release()
            try:
                _, rows, seconds = future.result()
            except Exception as error:
                failure(job, error)
                return
            with mutex:
                stats['ok'] += 1
                stats['rows'] += rows
                count = stats['ok'] + len(stats['fail'])
            self.log(f'[{count}/{len(todo)}] {job.sym} {job.a}..{job.b} rows={rows} {seconds:.1f}s')
        def fetcher(pool):
            # 每个网络线程依次领取任务；同一时刻在途请求数由 request_slot 的 N 个槽兜底。
            while not stop.is_set():
                with mutex:
                    job = next(queue, None)
                    if job is None:
                        return
                    taken[0] += 1
                inflight.acquire()      # 先占结果名额再请求：workers=1 时下载与写盘严格串行
                try:
                    started = time.monotonic()
                    df = self._prepare(job)
                except Exception as error:
                    inflight.release()
                    failure(job, error)
                    if _kind(error) in ('denied', 'session'):
                        stop.set()
                    continue
                pool.submit(self._finish, job, df, started).add_done_callback(lambda f, job=job: written(job, f))
        if self.client_factory and self.slots > 1 and any(j.endpoint in DAILY for j in todo):
            import multiprocessing
            self._processes = ProcessPoolExecutor(self.slots * OVERSUB, mp_context=multiprocessing.get_context('spawn'))
        try:
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix='theta-write') as pool:
                fetchers = [threading.Thread(target=fetcher, args=(pool,), name=f'theta-net-{i}')
                            for i in range(min(self.slots * OVERSUB, len(todo)))]
                for thread in fetchers:
                    thread.start()
                for thread in fetchers:
                    thread.join()
        finally:
            if self._processes is not None:
                self._processes.shutdown()
                self._processes = None
        if stop.is_set():
            stats['stopped'] = len(todo) - taken[0]
        stats.update(requests=self.requests - before[0], retries=self.retried - before[1],
                     resumed_parts=self.resumed_parts - before[2], derived=self.derived - before[3],
                     skipped=self.skipped - before[4], seconds=time.monotonic() - t0)
        stats.update({stage: elapsed - timing_before[stage] for stage, elapsed in self.timings.items()})
        self.log(f'完成 {stats["ok"]} 块 {stats["rows"]} 行，失败 {len(stats["fail"])}，请求 {stats["requests"]} 次，'
                 f'本地推导 {stats["derived"]} 块，免请求周末段 {stats["skipped"]} 个，{stats["seconds"]:.1f}s')
        if stats['requests']:
            self.log(f'阶段耗时：等待 {stats["wait_seconds"]:.2f}s，SDK 请求 {stats["request_seconds"]:.2f}s，'
                     f'本地整理 {stats["transform_seconds"]:.2f}s，写盘 {stats["write_seconds"]:.2f}s（阶段可能重叠）')
        return stats


def check_tier(client, tier: str = TIER):
    """账户实际档位低于声明档位时退出：否则会按错误的起点和并发发请求。"""
    have = getattr(client, 'options_subscription', None)
    if isinstance(have, int) and have < TIERS[tier][0]:
        names = {code: name for name, (code, _, _) in TIERS.items()}
        raise SystemExit(f'账户期权订阅为 {names.get(have, have)}，低于声明的 {tier}；改 --tier 或 THETADATA_TIER')
    return client


@dataclass
class SharedSession:
    """可 pickle 的会话凭据：子进程用它建 client，不重新登录。
    同一账户新登录会让旧会话失效（"Invalid session ID"，2026-10-08 实测），所以子进程必须沿用父进程的会话；
    除 session_uuid 外，字段即 ThetaClient(existing_authorized_client=...) 要读的属性；SDK 的 AuthToken 不能 pickle，只传 uuid。"""
    session_uuid: str
    mdds_type: str
    mdds_host: str
    mdds_port: str
    stock_subscription: int
    options_subscription: int
    index_subscription: int
    email: str = ''
    api_key: str | None = None
    creds_file: str | None = None

    @classmethod
    def of(cls, client):
        return cls(client.auth_token.session_uuid, *(getattr(client, k) for k in (
            'mdds_type', 'mdds_host', 'mdds_port', 'stock_subscription', 'options_subscription', 'index_subscription')))

    @property
    def auth_token(self):
        from thetadata.client import AuthToken
        return AuthToken(session_uuid=self.session_uuid)

    def __call__(self):
        from thetadata import ThetaClient
        import thetadecode
        return thetadecode.install(ThetaClient(existing_authorized_client=self, dataframe_type='polars'), _stream_received)


def make_client(tier: str = TIER):
    """SDK 的逐值解码换成 thetadecode（输出逐值相同）：SPY 1 分钟报价一天 92 万行，解码 22.2s → 1.15s。"""
    global _CLIENT
    with _CLIENT_MUTEX:
        if _CLIENT is None:
            from thetadata import ThetaClient
            import thetadecode
            _CLIENT = thetadecode.install(ThetaClient(dotenv_path=ENV, dataframe_type='polars'), _stream_received)
        return check_tier(_CLIENT, tier)


def load_range(endpoint: str, sym: str, start: date, end: date, params: dict | None = None, chunk: str | None = None,
               cache: Path | None = None, client=None, log=None, derive_local: bool = True,
               download: bool = True, raw: bool = False) -> pl.DataFrame:
    """读原始缓存，按需生成内存视图；download=False 严格离线，raw=True 保留供应商列。
    原始超集只在内存复用，不写目标子集。缺失数据下载失败即报错，不回退旧 slim 数据。"""
    params = params or {}
    chunk = chunk or DEFAULT_CHUNK.get(endpoint, "month")
    start, end = max(start, FIRST), min(end, last_complete_day())
    empty = lambda: pl.DataFrame() if raw else pl.DataFrame(schema=SCHEMAS[endpoint])
    if start > end:
        return empty()
    jobs = plan_series(endpoint, [sym], max(FIRST, _chunk_start(start, chunk)),
                       _chunk_end(end, chunk), chunk, params, cache)
    frames = []
    for job in jobs:
        lo, hi = max(start, job.a), min(end, job.b)
        sources = _sources(job)
        if not derive_local:
            sources = [s for s in sources if s[2] in (job.path, job.partial_path, None)]
        through, used = _cover(sources, lo, hi)
        if through < hi:
            if not download:
                raise FileNotFoundError(f'原始缓存未覆盖 {sym} {lo}..{hi}；请运行 download/thetadl.py')
            with SingleSession():
                stats = Downloader(client or make_client(), log=log or (lambda _: None)).run([job])
            if stats['fail'] or stats['stopped']:
                raise RuntimeError(f"ThetaData 下载失败：{stats['fail']}")
            through, used = _cover(_sources(job), lo, hi)
            if through < hi:
                raise RuntimeError(f'ThetaData 原始缓存仍缺失 {sym} {lo}..{hi}')
        df = _subset(job, used, raw=raw)
        if df is not None:
            frames.append(df)
    return pl.concat(frames) if frames else empty()


def load_cached(endpoint: str, sym: str, params=None, start=None, end=None, cache: Path | None = None, lazy: bool = False):
    """探索用只读入口：读取已有覆盖（允许历史缺口），不联网、不写原始子集。
    lazy=True 返回研究视图的 LazyFrame（不排序，行序同原始文件），调用方接过滤 / 投影、按自己的键排序后再 collect / sink。"""
    params = params or {}
    a = start or FIRST
    job = Job(endpoint, sym, a, end or last_complete_day(),
              _folder(endpoint, params, root_of(endpoint, params, cache), sym, a) / '_read.parquet', params)
    sources = _sources(job)
    if not sources:
        raise FileNotFoundError(f'no raw cache for {sym}: {params}')
    # 将可用覆盖并集拆成连续段；同一日期只从一个原始来源读取。
    used, cursor = [], job.a
    for a, b, _ in sorted(sources, key=lambda s: s[:2]):
        if b < cursor or a > job.b:
            continue
        through, segment = _cover(sources, max(cursor, a), min(job.b, b))
        used.extend(segment)
        cursor = through + timedelta(days=1)
    df = _subset(job, used, lazy=lazy)
    if df is None:
        df = pl.DataFrame(schema=SCHEMAS[endpoint])
        return df.lazy() if lazy else df
    return df


# --plan 估算：每天的合约数（到期 ≤ 10 天，call+put；已删的 IB2/TODO.md 一.4（git d2c6e57），取 2026-08 的上沿）与 Parquet 每行字节
# （2026-10-08 实测，zstd level 19：SPY 1 分钟报价 4.94 B/行；IWM 期权 EOD 16.9 B/行，按 19 留余量）。只用于排期，不影响下载。
CONTRACTS_PER_DAY = {'IWM': 1461, 'SPY': 2986, 'QQQ': 3132, 'RUTW': 2434, 'SPXW': 4548}
BYTES_PER_ROW = {'option-quote': 4.94, 'option-at-time': 5.3}
DEFAULT_BYTES_PER_ROW = 19.0


def _weekdays(a: date, b: date) -> int:
    return sum(1 for i in range((b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5)


def estimate(job: Job) -> tuple[int, int, int]:
    """(请求数, 预计行数, 预计字节)：盘中端点逐日一个请求；行数按每天合约数 × max_dte/10 × 每天行数。"""
    days = _weekdays(job.a, job.b)
    requests = days if job.endpoint in DAILY else 1
    contracts = CONTRACTS_PER_DAY.get(job.sym, 1500) * (job.params.get('max_dte') or 10) / 10   # 粗按到期天数线性放大
    if job.params.get('right', 'both') != 'both' or job.endpoint == 'put-eod':
        contracts /= 2
    if job.endpoint == 'option-quote':
        start, end = (datetime.strptime(job.params[k], '%H%M') for k in ('start', 'end'))
        step = {'1m': 1, '5m': 5, '10m': 10, '15m': 15, '30m': 30, '1h': 60}.get(job.params['interval'], 1)
        per_day = int((end - start).total_seconds() // 60 // step) + 1
    else:
        per_day = 1
    rows = int(days * contracts * per_day)
    return requests, rows, int(rows * BYTES_PER_ROW.get(job.endpoint, DEFAULT_BYTES_PER_ROW))


def _hhmm(text: str) -> str:
    if not re.fullmatch(r'\d{4}', text) or not (0 <= int(text[:2]) <= 23 and 0 <= int(text[2:]) <= 59):
        raise argparse.ArgumentTypeError(f'{text!r} 不是 HHMM 美东时间')
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("endpoint", choices=sorted(ENDPOINTS))
    ap.add_argument("targets", nargs="+", help="标的列表，期权可写 SYM:DTE 单独指定 max_dte；events 模式为事件文件路径")
    ap.add_argument('--tier', default=TIER, choices=list(TIERS),
                    help=f'订阅档，决定历史起点与请求槽数；默认取 THETADATA_TIER（当前 {TIER}）')
    ap.add_argument('--slots', type=int, default=None, help='网络并发，默认等于订阅档的账户并发，不能超过它')
    ap.add_argument("--start", type=date.fromisoformat, default=None, help='默认订阅档的历史起点')
    ap.add_argument("--end", type=date.fromisoformat, default=None)
    ap.add_argument("--chunk", default=None, choices=["day", "week", "month", "quarter", "year"],
                    help="默认 stock-eod 按年、其余按月")
    ap.add_argument("--max-dte", type=int, default=None)
    ap.add_argument("--strike-range", type=int, default=None, help="只要 ATM 附近 N 个行权价（服务端过滤）")
    ap.add_argument("--right", default="both", choices=["both", "call", "put"])
    ap.add_argument('--interval', default='1m', help='option-quote 的间隔（Value 最细 1m）')
    ap.add_argument('--window', default='0930-1600', help='option-quote 的美东时间窗 HHMM-HHMM，含两端')
    ap.add_argument('--times', type=_hhmm, nargs='+', default=None, help='option-at-time 的美东时点 HHMM，每个时点一套文件')
    ap.add_argument('--newest-first', action='store_true', help='从近往远下载（时间不够时先保住最近几年）')
    ap.add_argument('--workers', type=int, default=None,
                    help='已下载待写盘的结果上限，默认 槽数 × OVERSUB（让解码与下一个请求重叠）；网络并发见 --slots')
    ap.add_argument('--rpm', type=float, default=DEFAULT_RPM, help='默认 0，不主动节流；可设置每分钟请求上限')
    ap.add_argument('--retries', type=int, default=4, help='每个分片的瞬时错误重试次数')
    ap.add_argument("--cache", type=Path, default=None,
                    help='数据根；默认 hive 端点（期权 EOD / OI / 1m 报价）写 data/extra 的月分区，其余写 data/theta/raw/<SYM>/')
    ap.add_argument("--out", type=Path, default=None, help="events 模式输出目录")
    ap.add_argument("--plan", action="store_true", help="只列出要下的块与估算，不联网")
    ap.add_argument("--no-derive", action="store_true", help="兼容旧命令；原始下载始终禁止派生落盘")
    a = ap.parse_args(argv)
    first, tier_slots = TIERS[a.tier][1:]
    slots = tier_slots if a.slots is None else a.slots
    if not 1 <= slots <= tier_slots:
        ap.error(f'slots 必须在 1..{tier_slots}（{a.tier} 档账户并发）')
    a.start = a.start or first
    a.workers = slots * OVERSUB if a.workers is None else a.workers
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
    if a.endpoint == 'put-eod' and (a.strike_range is not None or a.right != 'both'):
        ap.error('put-eod 不接受 --strike-range / --right（文件名不区分）')
    if a.endpoint == 'option-oi' and a.strike_range is not None:
        ap.error('option-oi 不接受 --strike-range（SDK 不支持）')
    if a.endpoint == 'option-at-time' and not a.times:
        ap.error('option-at-time 必须给 --times HHMM ...')
    window = re.fullmatch(r'(\d{4})-(\d{4})', a.window)
    if a.endpoint == 'option-quote':
        if not window or window[1] > window[2]:
            ap.error('--window 必须是 HHMM-HHMM 且起点不晚于终点')
        _hhmm(window[1]), _hhmm(window[2])
        if not re.fullmatch(r'\d+[smh]', a.interval):
            ap.error('--interval 形如 1m / 5m / 1h')
    if a.endpoint in DAILY and (a.chunk or 'month') != 'month':
        ap.error('盘中逐日端点按月成文件，不接受其它 --chunk')
    chunk = a.chunk or DEFAULT_CHUNK.get(a.endpoint, "month")
    params = {"max_dte": a.max_dte, "strike_range": a.strike_range, "right": a.right}
    if a.endpoint == 'put-eod':
        params = {"max_dte": a.max_dte}     # 与 sellput/options.py 的任务身份一致，水位可以互认
    elif a.endpoint == 'option-oi':
        params = {"max_dte": a.max_dte, "right": a.right}
    elif a.endpoint == 'option-quote':
        params.update(interval=a.interval, start=window[1], end=window[2])
    variants = [{**params, 'time': t} for t in a.times] if a.endpoint == 'option-at-time' else [params]
    if a.endpoint == "events":
        jobs = plan_events(Path(a.targets[0]), params, a.out or (a.cache or CACHE) / "earn")
    else:
        jobs = []
        for target in a.targets:
            sym, _, dte = target.partition(':')
            if not sym:
                ap.error(f'{target!r}：缺标的代码（空代码会写到缓存根目录）')
            for variant in variants:
                p = dict(variant)
                if dte:
                    if a.endpoint in UNDERLYING or not dte.isdigit() or int(dte) <= 0:
                        ap.error(f'{target}：只有期权端点可写 SYM:DTE，且 DTE 为正整数')
                    p['max_dte'] = int(dte)
                if a.endpoint == 'put-eod' and p['max_dte'] is None:
                    ap.error(f'{target}：put-eod 必须给 --max-dte 或写成 SYM:DTE')
                if a.endpoint in INTRADAY and p['max_dte'] is None:
                    ap.error(f'{target}：{a.endpoint} 必须给 --max-dte 或写成 SYM:DTE（不限到期日的单日全链过大）')
                jobs += plan_series(a.endpoint, [sym], a.start, a.end or last_complete_day(), chunk, p, a.cache, first)
    if a.newest_first:
        jobs.sort(key=lambda j: j.a, reverse=True)
    todo = [j for j in jobs if not j.done()]
    # hive 分区只放超集：本地已有能推出整块的超集（如有 dte120 时要 dte50），不再下载子集写进分区
    covered = [j for j in todo if hive.dataset_of(j.endpoint, j.params) and derivable(j) == j.b]
    todo = [j for j in todo if j not in covered]
    jobs = [j for j in jobs if j not in covered]
    if covered:
        print(f'{len(covered)} 块可由 hive 里已有的超集推出，不下载')
    if a.plan:
        pacing = f'{a.rpm:g} RPM' if a.rpm else '不主动节流'
        print(f'{len(jobs)} 块，已缓存 {len(jobs) - len(todo)}，待下载原始数据 {len(todo)}；'
              f'订阅档 {a.tier}（起点 {first}），网络并发={slots}，{pacing}，流水线={a.workers}')
        if todo:
            requests, rows, size = map(sum, zip(*(estimate(j) for j in todo)))
            print(f'估算：请求 {requests:,} 次，约 {rows / 1e6:,.1f} 百万行，约 {size / 1e9:,.2f} GB'
                  f'（按每天合约数上沿，偏多；见 CONTRACTS_PER_DAY）')
        for j in todo[:20]:
            print(f"  {j.sym} {j.a}..{j.b} -> {j.out.relative_to(_root(j)) if j.out.is_relative_to(_root(j)) else j.out}")
        if len(todo) > 20:
            print(f"  ... 另 {len(todo) - 20} 块")
        return 0
    if not todo:
        print('所有请求区间均已缓存；未创建网络客户端。')
        return 0
    log = lambda s: print(s, flush=True)
    with SingleSession():
        client = make_client(a.tier)
        factory = SharedSession.of(client) if slots > 1 and any(j.endpoint in DAILY for j in todo) else None
        stats = Downloader(client, rpm=a.rpm, retries=a.retries, log=log, slots=slots,
                           client_factory=factory).run(jobs, a.workers)
    return 1 if stats["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
