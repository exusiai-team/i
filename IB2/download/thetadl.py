"""ThetaData 原始下载器 → data/extra 的 hive 分区（路径由 hive.path 给，数据集由 hive.dataset_of 给）：
  期权 EOD / put EOD → option_eod，OI → option_oi，报价 → option_quote_<iv>，at-time → option_at，
  均只下整月：报价、at-time 按 underlying=/year=/month= 一个月一个文件，EOD、OI 按 underlying=/year= 一年一个区间文件
  （按月写完由 hive.compact 并进去）；events → option_events（underlying=/year=）。
  标的日线不在这里下：只用 yfdata 的 yf_daily。

提速手段（按收益排序）：
  1. 已缓存原始块、.nodata 标记直接跳过；只含周末的区间不请求。绝不落盘派生子集。
  2. 按需过滤：max_dte / right 可减少数据；strike_range 可能反而变慢，不自动启用。
  3. 自适应切块：先按大块请求（减少请求数）；服务端报"请求太大"就自动二分重试。
  4. 只下整块（整月；events 一事件一块），直接写进 hive 分区；盘中端点逐日分片做检查点，中断后续传。
  5. 有界流水线：网络并发 = 订阅档的请求槽数（FREE 1、VALUE 2）；--workers 只控制在途结果数，请求可与写盘重叠；
     写盘线程数 --writers 默认 = 槽数（zstd 19 压缩是 CPU 活，单线程写在 2–4 核机器上会成瓶颈，2026-12-01 实测）。

订阅档由 --tier 或环境变量 THETADATA_TIER 决定（默认 free），它决定历史起点 FIRST 与请求槽数 SLOTS；
认证后核对 SDK 返回的 options_subscription，账户档位低于声明档位时直接退出。
联网只经 tdxclient.Client（第三方 Rust 客户端 thetadatadx，原生格式原样落盘；2026-11-30 起，取代官方 SDK + thetadecode）。
同一账户只能有一个会话：下载期间不要开官方 SDK、thetadatadx-mcp-server 或别的客户端。
以官方 Concurrent Requests 专页为准：不限每分钟次数，只限在途请求数。本机只开一个下载进程（SingleSession 文件锁），
进程内全部线程共用 N 个请求槽（信号量）；跨机器或其它程序仍需避免同时请求同一账户。

落盘保留 SDK 全部列、类型、值和行序；研究代码用 load_range() 在内存按需生成视图。
本地超集只在读取时复用；缺块才下载，已覆盖时不联网；分区里已有能推出整块的超集就不再下子集。

用法（在 IB2 目录运行）：
  python download/thetadl.py option-eod SPXW QQQ --max-dte 60 [--tier value] [--strike-range 40] [--plan]
  python download/thetadl.py option-eod SPXW:60 VIX:120 IWM:50    （每个标的单独的 max_dte）
  python download/thetadl.py put-eod SOXL QQQ --max-dte 45        （sellput 的 put 缓存：<SYM>_put_eod_dte<N>_<YYYYMM>）
  python download/thetadl.py option-trade-quote QQQ:10 --window 0930-1615 --tier standard   （逐笔成交 + NBBO → option_trade_quote）
  python download/thetadl.py option-greeks1 QQQ:10 --tier standard   （Greeks 一阶 + IV + 标的价，1 分钟 → option_greeks1_1m）
  python download/thetadl.py option-greeks-eod QQQ:3650 --tier standard   （Greeks EOD 全部阶数 + IV + OHLC，逐日 → option_greeks_eod）
  python download/thetadl.py option-quote-band QQQ:10 --interval 1s --window 0930-1615 --band 3 --nexp 2 --tier standard
    （1 秒 / tick 逐行权价：最近 2 个到期、ATM ±3%；去掉 --band --nexp 是 dte10 全链 → option_quoteb_1s）
  python download/thetadl.py events sellput/explore/earn/_events.parquet --max-dte 21
    （events 文件列：sym, entry, exit；每行一次请求，文件名 {sym}_{entry:%Y%m%d}.parquet；财报事件由 download/earn.py 按固定事件表调用）
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import itertools
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl

from paths import ENV, EXTRA
import hive

# 订阅档 → (SDK options_subscription 代码, 期权历史起点, 账户并发请求数)。
# 起点见 Subscriptions 页；并发见 https://thetadata.net/docs/Articles/Data-And-Requests/Concurrent-Requests.html
# value=1 为 2026-10-08 实测；free/standard/pro 的代码按档位顺序推定。
TIERS = {'free': (0, date(2023, 6, 1), 1), 'value': (1, date(2020, 1, 1), 2),
         'standard': (2, date(2016, 1, 1), 4), 'pro': (3, date(2012, 6, 1), 8)}
TIER = os.environ.get('THETADATA_TIER', 'free').strip().lower() or 'free'
if TIER not in TIERS:
    raise SystemExit(f'THETADATA_TIER={TIER!r} 无效，可选 {sorted(TIERS)}')
FIRST = TIERS[TIER][1]          # 当前档位的期权历史起点
SLOTS = TIERS[TIER][2]          # 当前档位的账户并发请求数
_CLIENT_MUTEX = threading.Lock()
_CLIENT = None


def et_today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def last_complete_day() -> date:
    """ThetaData 按美东日期判断"未来"，当天 EOD 可能还没出 → 最多取到美东昨天；
    美东当天是周末时没有交易、没有数据要出，当天也算走完（周六 10-31 就能下整个 10 月）。休市日不特判。"""
    today = et_today()
    return today if today.weekday() >= 5 else today - timedelta(days=1)


READY_LAG_H = 4   # 美东凌晨 4 点以后才算前一个交易日的数据已经发布


def ready_day(lag_hours: float = READY_LAG_H, now: datetime | None = None) -> date:
    """数据已经发布的最近交易日：美东时间往回推 lag_hours 小时取日期的前一天，再跳过周末（休市日不特判）。
    2026-12-22 00:01 美东去要 12-21，全部标的 0 行（ThetaData 半夜还没出）；12-17 是凌晨 2 点后取的，正常。
    所以按天补的地方用它，不用 last_complete_day（那个只按日历，半夜一过就把前一天当成已经走完）。"""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    d = (now - timedelta(hours=lag_hours)).date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


# ------------------------------------------------------------------ 锁

@contextmanager
def _locked_file(path: Path, blocking=True):   # 只给 SingleSession 用：保证本机只有一个下载进程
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


# 在途请求数不另设槽：全部请求经 tdxclient → thetadatadx，它的请求信号量按账户档位封顶（Standard 4，
# Config.max_concurrent_requests），超额的由它收 ResourceExhausted 退避重试。thetadl 曾在外面再套一层同样大小的信号量，
# 两层叠着只让线程多排一次队、统计出误导的“等待”（2026-12-01 去掉）。跨进程仍由 SingleSession 保证只有一个下载进程。


class SingleSession:
    """本机只开一个下载进程：进程级 OS 文件锁，异常退出自动释放。锁文件常驻、内容为空，文件存在不代表有进程在跑。"""

    def __init__(self, cache: Path = EXTRA):
        self.path = cache / ".thetadl.lock"

    def __enter__(self):
        self._lock = _locked_file(self.path, blocking=False)
        try:
            self._lock.__enter__()
        except (BlockingIOError, PermissionError):
            raise SystemExit('另一个 thetadl 下载进程正在运行。') from None
        return self

    def __exit__(self, *exc):
        self._lock.__exit__(*exc)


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
    # thetadatadx 的异常：类型名（NoDataFoundError、RateLimitError …）加 "gRPC status <驼峰码>: <信息>"
    if status in (401, 403) or any(k in s for k in ('PERMISSION_DENIED', 'UNAUTHENTICATED', 'PermissionDenied',
                                                    'Unauthenticated', 'AuthenticationError', 'InvalidCredentials',
                                                    'SubscriptionError')) or 'subscription' in s.lower():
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
                            "DISCONNECTED", "INTERNAL", "Connection", "timed out", "Timeout",
                            "Unavailable", "DeadlineExceeded", "ResourceExhausted", "Too many concurrent", "Internal",
                            "RateLimitError", "NetworkError", "ServerError")):
        return "transient"
    return "fatal"


# ------------------------------------------------------------------ 端点

# ---- 原始格式：thetadatadx 原生格式（DOWNLOAD.md 二；2026-12-01 起本机与 bucket 只有这一种，旧的官方 SDK 格式不再认）。
# date（YYYYMMDD 整数）+ ms_of_day / created_ms_of_day（美东毫秒）、expiration YYYYMMDD 整数、right 'C' / 'P'、
# 价格是最近的双精度（没有官方解码的浮点尾差）。"没有价格"原样是 0：报价里买卖两侧同时为 0（QQQ 2024-03 4.5 万行，
# 只有一侧的 0 行一行也没有），只出现在合约当天第一笔有效报价之前。**有效报价 = ask > 0**；真实的 0 买价（深度虚值）ask > 0。
# 视图只做整数运算与改名，不经文本、不经时区：交易日 = date 列，钟点 = ms_of_day 换成 Time；strike、bid、ask 是原始列，
# 调用方在视图上按它们过滤能下推到读文件（按行组 min / max 跳过）。
def _ymd_date(c: str) -> pl.Expr:
    """YYYYMMDD 整数 → Date（整数运算，不经文本）。"""
    v = pl.col(c).cast(pl.Int32)
    return pl.date(v // 10000, v // 100 % 100, v % 100)


def _ymd_int(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _clock_of(ms: str = 'ms_of_day') -> pl.Expr:
    """美东毫秒 → Time（Time 的物理值是当天纳秒）。"""
    return (pl.col(ms).cast(pl.Int64) * 1_000_000).cast(pl.Time)


_DAY, _EXP = _ymd_date('date').alias('date'), _ymd_date('expiration').alias('expiration')


# 视图函数的 sort=False 给惰性读用：排序挡住调用方过滤的下推，整段数据都得先排一遍，由调用方在过滤后自己排。
# where：作用在视图列上的条件（_scope），在排序之前过滤；交易日、到期日、钟点只算一遍。
def _view(v, keys: tuple, sort: bool, where):
    if where:
        v = v.filter(pl.all_horizontal(where))
    return v.sort(*keys) if sort else v


def _slim_option(raw, sort: bool = True, where=None):
    v = raw.select(_DAY, _EXP, "strike", "right", "bid", "ask", "close", "volume", "bid_size", "ask_size")
    return _view(v, ("date", "expiration", "right", "strike"), sort, where)


def _slim_quote(raw, sort: bool = True, where=None):
    """盘中报价视图：minute 为该行的美东钟点（每行 = 该时刻最后一笔 NBBO）；有效报价 = ask > 0。"""
    v = raw.select(_DAY, _clock_of().alias("minute"), _EXP, "strike", "right", "bid", "ask", "bid_size", "ask_size")
    return _view(v, ("date", "minute", "expiration", "right", "strike"), sort, where)


def _slim_oi(raw, sort: bool = True, where=None):
    """持仓量视图：每天 06:30 ET 前后发布，反映前一交易日收盘的持仓；date 取发布日。"""
    v = raw.select(_DAY, _EXP, "strike", "right", "open_interest")
    return _view(v, ("date", "expiration", "right", "strike"), sort, where)


def _not_today(b: date) -> date:
    """日线类端点（EOD、OI）服务端拒绝含美东当天的区间（"Cannot fetch current-day data"）；
    周末当天算走完（last_complete_day），请求时把终点收到美东昨天，周末没有数据，结果不变。"""
    return min(b, et_today() - timedelta(days=1))


def fetch_option_eod(client, sym, a, b, p):
    b = _not_today(b)
    raw = client.option_history_eod(start_date=a, end_date=b, symbol=sym, expiration="*", right=p.get("right", "both"),
                                    max_dte=p.get("max_dte"), strike_range=p.get("strike_range"))
    return raw


def fetch_put_eod(client, sym, a, b, p):
    return fetch_option_eod(client, sym, a, b, {**p, "right": "put"})


def fetch_option_oi(client, sym, a, b, p):
    b = _not_today(b)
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
    run.fetch = fetch          # 逐合约补缺（repair.gapfix_file）按 _isolate 同样的参数单独请求一个（到期日，单边，行权价）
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


@_single_day
def fetch_option_trade_quote(client, sym, d, p, expiration, right=None, strike=None):
    """逐笔成交 + 成交那一刻的 NBBO（一天一请求，2026-11-30 实测 QQQ dte2 一天 30 万行 3–7 s）。"""
    return client.option_history_trade_quote(symbol=sym, expiration=expiration, date=d, start_time=_hms(p['start']),
                                             end_time=_hms(p['end']), **_narrow(p, expiration, right, strike))


_EXPIRATIONS: dict[str, list[date]] = {}


def _expirations(client, sym: str) -> list[date]:
    """标的的全部到期日（进程内 memo，一个下载进程只列一次）。"""
    if sym not in _EXPIRATIONS:
        _EXPIRATIONS[sym] = client.option_list_expirations(symbol=sym)['expiration'].cast(pl.String).str.to_date().to_list()
    return _EXPIRATIONS[sym]


@_single_day
def fetch_option_greeks1(client, sym, d, p, expiration, right=None, strike=None):
    """Greeks 一阶 + IV（带 underlying_price）。服务端这个端点没有 max_dte 参数：expiration='*' 时按到期日逐个请求
    d..d+max_dte 内的到期日，原样串接（同 _isolate 的拼法）；都没有数据时报无数据。"""
    kw = dict(symbol=sym, date=d, interval=p['interval'], start_time=_hms(p['start']), end_time=_hms(p['end']),
              right=right or p.get('right', 'both'), strike='*' if strike is None else f'{strike:.3f}')
    if expiration != '*':
        return client.option_history_greeks_first_order(expiration=expiration, **kw)
    last = d + timedelta(days=p['max_dte']) if p.get('max_dte') is not None else date.max
    frames = []
    for e in _expirations(client, sym):
        if d <= e <= last:
            df, error = _attempt(lambda: client.option_history_greeks_first_order(expiration=e, **kw))
            if error is not None:
                raise error
            if df is not None and not df.is_empty():
                frames.append(df)
    if not frames:
        raise LookupError(f'No data found for {sym} {d} greeks1')
    return pl.concat(frames)


@_single_day
def fetch_option_greeks_eod(client, sym, d, p, expiration, right=None, strike=None):
    """Greeks EOD：每个合约每天一行，带一到三阶全部 Greeks、IV、标的价，以及当天 OHLC、成交量、收盘 NBBO（用户 2026-12-13，B10）。
    服务端 expiration='*' 只接受单日，按日请求；带 max_dte。利率用服务端默认（SOFR）、股息 0，与官方 EOD Greeks 口径一致。"""
    return client.option_history_greeks_eod(symbol=sym, expiration=expiration, start_date=d, end_date=d,
                                            **_narrow(p, expiration, right, strike))


def _band_contracts(client, sym: str, d: date, p: dict) -> list[tuple[date, float]]:
    """这一天要逐行权价请求的 (到期日, 行权价)：一次当天 EOD（expiration='*' + max_dte）定到期日与行权价；
    nexp 只取最近 N 个到期日；band 只取 |行权价 / ATM − 1| ≤ band%，ATM 是最近到期日收盘时 call、put 中间价最接近的行权价
    （平价）；不给 band 就是这些到期日的全部行权价（全链）。"""
    eod = client.option_history_eod(symbol=sym, expiration='*', start_date=d, end_date=d, max_dte=p['max_dte'])
    if eod.is_empty():
        return []
    eod = eod.select(_EXP, pl.col('strike').cast(pl.Float64).round(3), 'right',
                     ((pl.col('bid') + pl.col('ask')) / 2).alias('mid')).filter(pl.col('expiration') >= d)
    exps = sorted(eod['expiration'].unique().to_list())[:p.get('nexp') or None]
    eod = eod.filter(pl.col('expiration').is_in(exps))
    if p.get('band'):
        near = eod.filter(pl.col('expiration') == exps[0])
        par = (near.pivot('right', index='strike', values='mid', aggregate_function='first')
               .filter((pl.col('C') > 0) & (pl.col('P') > 0)) if {'C', 'P'} <= set(near['right']) else pl.DataFrame())
        atm = (par.sort((pl.col('C') - pl.col('P')).abs())['strike'][0] if par.height
               else near['strike'].sort()[near.height // 2])
        eod = eod.filter((pl.col('strike') / atm - 1).abs() <= p['band'] / 100)
    return sorted(set(eod.select('expiration', 'strike').iter_rows()))


BAND_RETRIES, BAND_PAUSE = 5, 1.0   # 逐行权价请求的就地重试（断流、瞬时错误），用完才让整天重来


def fetch_option_quote_band(client, sym, a, b, p):
    """1 秒 / tick 报价：服务端对这两种间隔的行权价通配慢 10–100 倍且常断流、多日请求被拒（2026-11-30 实测），
    只能逐个"行权价·日"请求，call+put 一个请求（right='both'，比分开请求快 50%）。一天的请求在同一个请求槽里依次发；
    并发靠 Downloader 同时跑多天。单个行权价无数据就跳过；太大或服务端数据损坏的记进 take_gaps()。"""
    if a != b:
        raise ValueError(f'option-quote-band 只接受单日请求：{a}..{b}')
    frames = []
    for e, k in _band_contracts(client, sym, a, p):
        call = lambda: client.option_history_quote(symbol=sym, expiration=e, strike=f'{k:.3f}', right='both', date=a,
                                                   interval=p['interval'], start_time=_hms(p['start']),
                                                   end_time=_hms(p['end']))
        for attempt in range(BAND_RETRIES + 1):
            try:
                df, error = _attempt(call)
                break
            except Exception as err:  # noqa: BLE001
                if _kind(err) not in ('dropped', 'transient', 'session') or attempt == BAND_RETRIES:
                    raise
                time.sleep(BAND_PAUSE * (attempt + 1))
        if error is not None:
            _LOCAL.gaps = getattr(_LOCAL, 'gaps', []) + [
                {'sym': sym, 'date': a.isoformat(), 'expiration': e.isoformat(), 'right': 'both', 'strike': k,
                 'error': str(error).replace('\n', ' ')[:300]}]
        elif df is not None and not df.is_empty():
            frames.append(df)
    if not frames:
        raise LookupError(f'No data found for {sym} {a} quote band')
    return pl.concat(frames)


ENDPOINTS = {"option-eod": fetch_option_eod, "put-eod": fetch_put_eod,
             "events": fetch_option_eod, "option-oi": fetch_option_oi, "option-at-time": fetch_option_at_time,
             "option-quote": fetch_option_quote, "option-trade-quote": fetch_option_trade_quote,
             "option-greeks1": fetch_option_greeks1, "option-quote-band": fetch_option_quote_band,
             "option-greeks-eod": fetch_option_greeks_eod}
WINDOWED = {"option-quote", "option-trade-quote", "option-greeks1", "option-quote-band"}   # 带 --window 时间窗（params start / end）的端点
DROP_RETRIES, DROP_PAUSE = 10, 1.0   # 断流（_kind 'dropped'）另给的快速重发次数与间隔，用完再按瞬时错误退避
# 会话失效（_kind 'session'）的重试间隔，不走指数退避。2026-10-11 实测会话失效后 5+10+20+40 秒的退避
# 占了两个槽约 27% 的时间：短暂失效隔几秒就好，真失效等多久都没用，早点失败让 run.py 重新登录更省。
SESSION_PAUSE = 3
# 执行者（网络线程 / 盘中逐日线程）数 = 请求槽数 × OVERSUB。请求返回就空出 thetadatadx 的一个槽，拼接、写分片都在槽外做；
# 执行者只有槽数那么多时，它做这些的这段时间槽是空的。多一倍执行者，槽外的工作由另一个执行者顶上，
# 在途请求数由 thetadatadx 的请求信号量（= 槽数）封顶。
OVERSUB = 2
# 盘中块分片落盘后网络就去领下一块，月文件的 zstd 19 压缩在写盘池里排队；每个写盘线程最多积压这么多块，
# 超过才让网络等（只防压缩长期跟不上时 zstd 1 分片把盘撑满，正常不触发）。
BACKLOG = 8
# 每隔这么多秒打一行「诊断」（tdxclient.Meter：SDK 调用数、槽占用、每次耗时、行/秒），run 收尾再打一行全程的。
# 槽占用≈100% 而行/秒低 = 服务端出数慢；槽占用低 = 本地没喂满（见 tdxclient.Meter 文件头）。
DIAG_EVERY = 300
# 逐日任务的内存闸（MemGate）：thetadatadx 把一天的响应整个读进内存再转 polars，峰值约每行 MEM_PER_ROW 字节（MEM_PER_ROW_BY 按端点覆盖）。
# 2026-12-02 NDXP 2022 起每天约 430 万行，8 天在途时下载进程 13–15 GB，16 GB runner 被饿死（之前 run 46689643733
# 「runner lost communication」同因）。在途天的预估合计不超过总内存的 MEM_SHARE，可用内存低于 MEM_FLOOR_GB 也不放新的；
# 至少放行一天，不会卡死。预估按该标的已落盘日分片的行数（续下时读分片元数据），普通标的每天几十 MB，照旧并行。
MEM_PER_ROW = 450
# 按端点覆盖：option-quote-band 一天是逐个「行权价·日」请求（每个约 4.8 万行，SDK 峰值只有几十 MB），一天的内存就是累积的
# polars 小表。2026-12-03 用 QQQ 2025-08-29（719 万行、148 个合约）实测 60 B/行，pl.concat（rechunk=False 不复制）
# 加写分片只多约 3 B/行；云端 2 天在途时 thetadl RSS 1.2 GB 也对得上。按 450 估时 QQQ 一天 3.4 GB、只放 2 天、4 槽空一半。
# 取 150（实测的 2.5 倍）：QQQ 一天 ~1.1 GB，16 GB runner 放 7 天，槽占满；估小了还有 MEM_FLOOR_GB 和 cloud guard 兜底。
MEM_PER_ROW_BY = {'option-quote-band': 150}
MEM_SHARE = 0.55
MEM_FLOOR_GB = 3.0
# 逐日请求、按月成文件的盘中端点：每天一个 .parts 分片，月末流式拼接，内存只装一天。
DAILY = {"option-at-time", "option-quote", "option-trade-quote", "option-greeks1", "option-quote-band", "option-greeks-eod"}
# 允许 SYM:all（不限到期日）的盘中端点：trade_quote 只记成交，不限 dte 只比 dte10 多 1.3–1.5 倍（2024 EOD 成交笔数，
# 2026-12-02）；报价类单日全链过大，仍须写 SYM:N。文件名里是 dteNone，_superset 视为任意 dte 的超集。
UNLIMITED_DTE = {"option-trade-quote"}
INTRADAY = DAILY | {"option-oi"}   # 时间列是 timestamp，不是 EOD 的 created


# ------------------------------------------------------------------ 任务

# 研究视图只在读取时投影，绝不用于写入原始缓存。
def _slim_trade_quote(raw, sort: bool = True, where=None):
    """逐笔视图：time 是成交的美东钟点（毫秒），quote_time 是配对 NBBO 的钟点。"""
    v = raw.select(
        _DAY, _clock_of().alias("time"), _clock_of('quote_ms_of_day').alias("quote_time"), _EXP, "strike", "right",
        "sequence", "condition", "size", "exchange", "price", "bid", "ask", "bid_size", "ask_size",
    )
    return _view(v, ("date", "time", "sequence"), sort, where)


def _slim_greeks1(raw, sort: bool = True, where=None):
    """Greeks 一阶视图：bid、ask 两侧同 0 为"没有价格"（有效报价 = ask > 0）；underlying_price 是该分钟的标的价。"""
    v = raw.select(
        _DAY, _clock_of().alias("minute"), _EXP, "strike", "right", "bid", "ask",
        "delta", "theta", "vega", "rho", pl.col("implied_volatility").alias("implied_vol"), "iv_error", "underlying_price",
    )
    return _view(v, ("date", "minute", "expiration", "right", "strike"), sort, where)


_GREEKS_EOD = ('delta', 'gamma', 'theta', 'vega', 'rho', 'vanna', 'charm', 'vomma', 'veta', 'speed', 'zomma', 'color',
               'ultima')


def _slim_greeks_eod(raw, sort: bool = True, where=None):
    """Greeks EOD 视图：每个合约每天一行；close / volume 是当天成交（没成交时为 0），bid / ask 是收盘 NBBO，
    Greeks 与 IV 按收盘报价和 underlying_price 算。原始文件另有 open / high / low / count / epsilon / lambda / d1 / d2 等列。"""
    v = raw.select(_DAY, _EXP, "strike", "right", "bid", "ask", "close", "volume", "bid_size", "ask_size", *_GREEKS_EOD,
                   pl.col("implied_volatility").alias("implied_vol"), "iv_error", "underlying_price")
    return _view(v, ("date", "expiration", "right", "strike"), sort, where)


TRANSFORMS = {'option-eod': _slim_option, 'put-eod': lambda raw, sort=True, where=None: _slim_option(raw, sort, where).drop('right'),
              'events': _slim_option, 'option-oi': _slim_oi,
              'option-at-time': _slim_quote, 'option-quote': _slim_quote,
              'option-trade-quote': _slim_trade_quote, 'option-greeks1': _slim_greeks1, 'option-quote-band': _slim_quote,
              'option-greeks-eod': _slim_greeks_eod}
_OPTION_SCHEMA = {'date': pl.Date, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String, 'bid': pl.Float64,
                  'ask': pl.Float64, 'close': pl.Float64, 'volume': pl.Int64, 'bid_size': pl.Int64, 'ask_size': pl.Int64}
_QUOTE_SCHEMA = {'date': pl.Date, 'minute': pl.Time, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String,
                 'bid': pl.Float64, 'ask': pl.Float64, 'bid_size': pl.Int64, 'ask_size': pl.Int64}
SCHEMAS = {'option-eod': _OPTION_SCHEMA, 'put-eod': {k: v for k, v in _OPTION_SCHEMA.items() if k != 'right'},
           'option-oi': {'date': pl.Date, 'expiration': pl.Date, 'strike': pl.Float64, 'right': pl.String,
                         'open_interest': pl.Int64},
           'option-at-time': _QUOTE_SCHEMA, 'option-quote': _QUOTE_SCHEMA, 'option-quote-band': _QUOTE_SCHEMA,
           'option-trade-quote': {'date': pl.Date, 'time': pl.Time, 'quote_time': pl.Time, 'expiration': pl.Date,
                                  'strike': pl.Float64, 'right': pl.String, 'sequence': pl.Int64, 'condition': pl.Int64,
                                  'size': pl.Int64, 'exchange': pl.Int64, 'price': pl.Float64, 'bid': pl.Float64,
                                  'ask': pl.Float64, 'bid_size': pl.Int64, 'ask_size': pl.Int64},
           'option-greeks1': {'date': pl.Date, 'minute': pl.Time, 'expiration': pl.Date, 'strike': pl.Float64,
                              'right': pl.String, 'bid': pl.Float64, 'ask': pl.Float64, 'delta': pl.Float64,
                              'theta': pl.Float64, 'vega': pl.Float64, 'rho': pl.Float64, 'implied_vol': pl.Float64,
                              'iv_error': pl.Float64, 'underlying_price': pl.Float64},
           'option-greeks-eod': {**_OPTION_SCHEMA, **{g: pl.Float64 for g in _GREEKS_EOD},
                                 'implied_vol': pl.Float64, 'iv_error': pl.Float64, 'underlying_price': pl.Float64}}


def research_view(raw, endpoint='option-eod', sort: bool = True, where=None):
    """按需生成研究列；支持 DataFrame/LazyFrame，不修改文件或输入。sort=False 不排序（惰性读，调用方过滤后自己排）。
    where：视图列上的条件列表（排序前过滤）。"""
    view = TRANSFORMS[endpoint](raw, sort, where)
    return view.cast(SCHEMAS['option-eod' if endpoint == 'events' else endpoint])


def _day_between(lo: date, hi: date) -> pl.Expr:
    """原始 date 整数列上的交易日区间：直接比整数，读文件时用得上行组的 min / max（原始文件按日期排好，一天一到几个行组）。"""
    return pl.col('date').is_between(_ymd_int(lo), _ymd_int(hi))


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
    其它文件（.nodata、.gaps.json）哈希整个内容。读 footer 每个文件约 40 µs（QQQ 164 个文件 6 ms，#114），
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
    """原始响应带 date 与 ms_of_day（盘中、OI）或 created_ms_of_day（EOD）。都没有的文件不算原始数据：读不出 parquet 头的
    损坏文件，或旧的官方 SDK 格式（created / timestamp，2026-12-01 起不再认，见上面「原始格式」）。"""
    try:
        schema = _schema(path)
        return 'date' in schema and ('ms_of_day' in schema or 'created_ms_of_day' in schema)
    except (OSError, pl.exceptions.PolarsError):
        return False


# 落盘一律 zstd level 19（用户 2026-10-08 指定）：比 polars 默认的 zstd 小约 13%，写 100 万行约多 1.5 秒，不改变数据。
PARQUET = dict(compression='zstd', compression_level=19)
# 续传分片是临时文件，月文件写成后删除：用 zstd 1，少占下载线程的 CPU。
PART = dict(compression='zstd', compression_level=1)
# 盘中月文件的压缩级别（--zstd-level）：默认 19。云端队列在 4 核 runner 上用 3——zstd 19 比 3 慢约 24 倍、只小约 13%，
# 会把 CPU 吃满拖住下载；再由并行作业把 bucket 里这些文件重压成 19（2026-12-01 用户定）。EOD / OI 会反复并成年文件，始终 19。
DAILY_ZSTD = 19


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
    path: Path                     # 目标 parquet（整块，在 hive 分区里）
    params: dict = field(default_factory=dict)

    @property
    def out(self) -> Path:
        return self.path

    @property
    def nodata(self) -> Path:
        return self.path.with_suffix(".nodata")

    def identity(self):
        return {'storage': 'sdk-raw-v1', 'endpoint': self.endpoint, 'sym': self.sym,
                'start': self.a.isoformat(), 'params': _norm(self.params)}

    @property
    def partdir(self) -> Path:
        key = hashlib.sha256(json.dumps(self.identity(), sort_keys=True).encode()).hexdigest()[:16]
        return self.path.with_suffix('.parts') / key

    def done(self) -> bool:
        """已缓存：.nodata，或文件是完整的原始响应（0 字节、截断等损坏文件不算），
        或（hive.COMPACT 的数据集）月文件已并进同目录同规格的区间文件。只认同规格：被别的超集覆盖由 main 的超集检查报告。"""
        if self.nodata.exists() or _is_raw(self.path):
            return True
        own = hive.span(self.path.name)
        if own is None or hive.dataset_of(self.endpoint, self.params) not in hive.COMPACT:
            return False
        try:
            names = [e.name for e in os.scandir(self.path.parent)]
        except OSError:
            return False
        for name in names:
            s = hive.span(name)
            if s and s[0] == own[0] and s[1] <= own[1] <= s[2] and (s[3] or _is_raw(self.path.parent / name)):
                return True
        return False


def _months(start: date, end: date):
    """与 [start, end] 相交的自然月块 (月初, 月末)：起点取整到月初，末月截到 end。"""
    m = date(start.year, start.month, 1)
    while m <= end:
        last = _month_end(m)
        yield m, min(last, end)
        m = last + timedelta(days=1)


# 代码在 ThetaData 里的有效区间（含两端；None = 不限）。ThetaData 按当时的代码存数据：2022-06-09 以前用 META 查不到
# Facebook，而 2021-07 → 2022-01 的「META」是元宇宙 ETF（Roundhill，行权价 7–27，2022-02 改名 METV）。整月落在区间外
# 的块不规划、不请求（上市前的月份原来每月白跑 3–20 s 记一个 .nodata）。只记有把握的日子：上市当月照常请求。
TICKER_SPANS: dict[str, tuple[date | None, date | None]] = {
    'FB': (None, date(2022, 6, 8)), 'META': (date(2022, 6, 9), None),
    'SNAP': (date(2017, 3, 2), None), 'NIO': (date(2018, 9, 12), None), 'MRNA': (date(2018, 12, 7), None),
    'DELL': (date(2018, 12, 28), None), 'CRWD': (date(2019, 6, 12), None), 'PLTR': (date(2020, 9, 30), None),
    'COIN': (date(2021, 4, 14), None), 'APP': (date(2021, 4, 15), None), 'SOFI': (date(2021, 6, 1), None),
    'HOOD': (date(2021, 7, 29), None), 'TSLL': (date(2022, 8, 9), None), 'ARM': (date(2023, 9, 14), None),
    'IBIT': (date(2024, 1, 11), None),
    'SPCX': (date(2026, 6, 12), None), 'ANT': (date(2026, 11, 19), None),   # SpaceX、Anthropic 2026 年上市
}
# 改名接续：新代码 → (旧代码, 新代码启用日)。存储按当时的代码（FB 段在 underlying=FB 下），读新代码时视图把旧代码那段接在前面。
RENAMES: dict[str, tuple[str, date]] = {'META': ('FB', date(2022, 6, 9))}


def in_span(sym: str, a: date, b: date) -> bool:
    """[a, b] 与 sym 的有效区间相交（TICKER_SPANS 没记的标的不限）。"""
    lo, hi = TICKER_SPANS.get(sym, (None, None))
    return (lo is None or b >= lo) and (hi is None or a <= hi)


def splice(sym: str, start: date, end: date, read, empty):
    """改名接续：sym 有旧代码且 start 早于启用日时，按 [start, 启用日前一天] 读旧代码、[启用日, end] 读新代码，按日期接起来。
    read(代码, 起, 止) 返回数据框 / LazyFrame / None（没有缓存）；两段都没有时返回 empty()。
    没有改名或不跨启用日时返回 None，调用方照常读 sym（不会读到新代码启用前、可能属于别的标的的数据）。"""
    ren = RENAMES.get(sym)
    if not ren or start >= ren[1]:
        return None
    old, d = ren
    parts = [read(old, start, min(end, d - timedelta(days=1)))]
    if end >= d:
        parts.append(read(sym, d, end))
    parts = [p for p in parts if p is not None and not (isinstance(p, pl.DataFrame) and p.width == 0)]
    return pl.concat(parts, how='vertical_relaxed') if parts else empty()


def _month_end(a: date) -> date:
    """a 所在自然月的最后一天。"""
    return date(a.year + a.month // 12, a.month % 12 + 1, 1) - timedelta(days=1)


def _intraday_kind(endpoint: str, params: dict) -> str:
    """盘中文件名里区分数据身份的部分：interval、时间窗、时点、行权价段、单边，都要能从文件名读回（_parse_name）。"""
    if endpoint == 'option-oi':
        kind = 'oi'
    elif endpoint == 'option-at-time':
        kind = f"at{params['time']}"
    elif endpoint == 'option-trade-quote':
        kind = f"tq_{params['start']}-{params['end']}"
    elif endpoint == 'option-greeks-eod':
        kind = 'greekseod'
    elif endpoint == 'option-greeks1':
        kind = f"greeks1_{params['interval']}_{params['start']}-{params['end']}"
    elif endpoint == 'option-quote-band':
        band = f"_b{params['band']}" if params.get('band') else ''
        nexp = f"_n{params['nexp']}" if params.get('nexp') else ''
        kind = f"quoteb_{params['interval']}_{params['start']}-{params['end']}{band}{nexp}"
    else:
        kind = f"quote_{params['interval']}_{params['start']}-{params['end']}"
    sr = f"_sr{params['strike_range']}" if params.get('strike_range') else ''
    rt = '' if params.get('right', 'both') == 'both' else f"_{params['right']}"
    return f'{kind}{sr}{rt}'


def root_of(cache: Path | None = None) -> Path:
    """数据根：显式给了 cache（单测的临时目录）就用它，否则 data/extra（EXTRA）。"""
    return EXTRA if cache is None else cache


def _root(job: 'Job') -> Path:
    """由 Job.path 反推数据根（hive.path 的逆：按月分区往上 5 层，按年 4 层）。"""
    return job.path.parents[4 if hive.depth(hive.dataset_of(job.endpoint, job.params)) == 'month' else 3]


def _name(endpoint: str, sym: str, params: dict, a: date, b: date) -> str:
    """块文件名（与 _parse_name 互逆），时间标签只有整月 YYYYMM 一种，取 a 所在月（b 不入名）。
    hive.COMPACT 的数据集写完后由 hive.compact 并成 YYYYMM-YYYYMM 区间文件，_parse_name 两种都认。
    单测为提速直接建的月内短块也用这个名字：它们只测下载器本身，不要当作覆盖整月的数据去读。"""
    tag = f"{a:%Y%m}"
    if endpoint == "option-eod":
        sr = f"_sr{params['strike_range']}" if params.get("strike_range") else ""
        rt = "" if params.get("right", "both") == "both" else f"_{params['right']}"
        return f"{sym}_eod{sr}{rt}_dte{params.get('max_dte')}_{tag}.parquet"
    if endpoint == "put-eod":
        return f"{sym}_put_eod_dte{params.get('max_dte')}_{tag}.parquet"
    if endpoint in INTRADAY:
        return f"{sym}_{_intraday_kind(endpoint, params)}_dte{params.get('max_dte')}_{tag}.parquet"
    raise ValueError(f'{endpoint} 没有按月命名的块文件（events 的文件名见 plan_events）')


def job_at(endpoint: str, sym: str, a: date, b: date, params: dict, cache: Path | None = None) -> 'Job':
    """[a, b] 这一块的任务，文件放在 a 所在的 hive 分区（hive.path）。"""
    name = _name(endpoint, sym, params, a, b)
    return Job(endpoint, sym, a, b, hive.path(hive.dataset_of(endpoint, params), sym, name, a.year, a.month,
                                              root_of(cache)), params)


def plan_series(endpoint, syms, start, end, params, cache: Path | None = None, first: date | None = None,
                partial: bool = False) -> list[Job]:
    """每个标的按自然月生成任务，直接写进 hive 月分区（hive.path；#113，用户 2026-10-23）。
    只下整月：起点取整到月初，未走完的当月与被 --end 截断的月不下，分区里只有整月文件。
    first 是订阅档的历史起点，默认取当前档位 FIRST。
    partial=True（--partial，2026-12-17 订阅 12 月底停、补不到整月时用）：按 [start, end] 原样切块，起点不取整、末月不必走完。
    块文件名仍是 YYYYMM，与整月文件同名，所以只许写进单独的数据根（--cache），不能混进主数据根。"""
    if partial and cache is None:
        raise ValueError('--partial 只能配 --cache 写单独的数据根（月内短块与整月文件同名，混进主数据根会被当成整月）')
    end = min(end, last_complete_day())
    lo = max(start, first or FIRST)
    jobs = []
    for sym in syms:
        for a, b in _months(lo, end):
            if partial:
                a = max(a, lo)
                if in_span(sym, a, b):
                    jobs.append(job_at(endpoint, sym, a, b, params, cache))
            elif b == _month_end(a) and in_span(sym, a, b):      # 代码有效区间外的整月不请求（TICKER_SPANS）
                jobs.append(job_at(endpoint, sym, a, b, params, cache))
    return jobs


def plan_events(file: Path, params, out: Path) -> list[Job]:
    """事件表每行一块（entry..exit），写到数据根 out 的 option_events/underlying=<SYM>/year=<entry 年>/。"""
    if not file.exists():
        raise SystemExit(f"事件文件不存在：{file}）")
    ev = pl.read_parquet(file) if file.suffix == ".parquet" else pl.read_csv(file, try_parse_dates=True)
    ev = ev.filter(pl.col("exit") <= last_complete_day())
    return [Job("events", r["sym"], r["entry"], r["exit"],
                hive.path('option_events', r["sym"], f"{r['sym']}_{r['entry']:%Y%m%d}.parquet", r["entry"].year, root=out),
                params) for r in ev.iter_rows(named=True)]


# ------------------------------------------------------------------ 读取时复用原始超集（不落盘）
# 同一标的目录里已有原始超集时，读取侧按需筛选行并生成研究视图，不写目标块：
#   max_dte 大的 ⊇ 小的（服务端按 (expiration - date) 天数 ≤ max_dte 过滤，含等号），call+put ⊇ 单边，
#   覆盖目标区间的月块 ⊇ 其中任意日期段。strike_range 依赖每日 ATM，不参与推导。
# 2026-09-30 对照 138 个月的真实下载：dte50→put dte45 113 个月、put dte45→dte16 25 个月全部逐值相等。

_RIGHTS = {'both': frozenset('CP'), 'put': frozenset('P'), 'call': frozenset('C')}
_SORT = {'option-eod': ['date', 'expiration', 'right', 'strike'], 'put-eod': ['date', 'expiration', 'strike'],
         'option-oi': ['date', 'expiration', 'right', 'strike'],
         'option-at-time': ['date', 'minute', 'expiration', 'right', 'strike'],
         'option-quote': ['date', 'minute', 'expiration', 'right', 'strike'],
         'option-trade-quote': ['date', 'time', 'sequence'],
         'option-greeks1': ['date', 'minute', 'expiration', 'right', 'strike'],
         'option-quote-band': ['date', 'minute', 'expiration', 'right', 'strike'],
         'option-greeks-eod': ['date', 'expiration', 'right', 'strike']}


def _tag_span(tag: str) -> tuple[date, date]:
    """文件名里的 YYYYMM → 该月 (月初, 月末)；hive.compact 拼成的 YYYYMM-YYYYMM → (起月月初, 止月月末)。"""
    lo, _, hi = tag.partition('-')
    hi = hi or lo
    return date(int(lo[:4]), int(lo[4:]), 1), _month_end(date(int(hi[:4]), int(hi[4:]), 1))


@lru_cache(maxsize=None)
def _parse_name(sym: str, stem: str):
    """文件名 → (端点, 参数, 区间)；不是本下载器的命名返回 None。命名规则见 _name。
    纯函数、按 (标的, 文件名) memo：返回的 params 是共享的，调用方不要原地改。"""
    tag = r'(?P<tag>\d{6}(?:-\d{6})?)'
    s = re.escape(sym)
    tail = rf'(?:_sr(?P<sr>\d+))?(?:_(?P<right>call|put))?_dte(?P<dte>\d+|None)_{tag}'
    for endpoint, pattern in (('put-eod', rf'{s}_put_eod_dte(?P<dte>\d+|None)_{tag}'),
                              ('option-eod', rf'{s}_eod{tail}'),
                              ('option-oi', rf'{s}_oi{tail}'),
                              ('option-greeks-eod', rf'{s}_greekseod{tail}'),
                              ('option-at-time', rf'{s}_at(?P<time>\d{{4}}){tail}'),
                              ('option-trade-quote', rf'{s}_tq_(?P<start>\d{{4}})-(?P<end>\d{{4}}){tail}'),
                              ('option-greeks1', rf'{s}_greeks1_(?P<interval>\w+?)_(?P<start>\d{{4}})-(?P<end>\d{{4}}){tail}'),
                              ('option-quote-band', rf'{s}_quoteb_(?P<interval>[a-z0-9]+?)_(?P<start>\d{{4}})-(?P<end>\d{{4}})'
                                                    rf'(?:_b(?P<band>\d+))?(?:_n(?P<nexp>\d+))?{tail}'),
                              ('option-quote', rf'{s}_quote_(?P<interval>\w+?)_(?P<start>\d{{4}})-(?P<end>\d{{4}}){tail}')):
        m = re.fullmatch(pattern, stem)
        if m:
            break
    else:
        return None
    g = m.groupdict()
    params = {'max_dte': None if g['dte'] == 'None' else int(g['dte'])}
    if endpoint != 'put-eod':
        params.update(right=g['right'] or 'both', strike_range=int(g['sr']) if g['sr'] else None)
    params.update({k: g[k] for k in ('time', 'interval', 'start', 'end') if g.get(k)})
    params.update({k: int(g[k]) for k in ('band', 'nexp') if g.get(k)})
    return endpoint, params, _tag_span(g['tag'])


def _rights(endpoint: str, params: dict) -> frozenset:
    return frozenset('P') if endpoint == 'put-eod' else _RIGHTS[params.get('right') or 'both']


def _superset(endpoint: str, params: dict, job: Job) -> bool:
    if endpoint == job.endpoint and _norm(params) == _norm(job.params):
        return True
    if job.endpoint in INTRADAY or endpoint in INTRADAY:
        # 盘中：同端点、同 interval / 时点、同行权价段；max_dte 大的 ⊇ 小的，call+put ⊇ 单边，长时间窗 ⊇ 短时间窗。
        if endpoint != job.endpoint or params.get('strike_range') != job.params.get('strike_range'):
            return False
        if any(params.get(k) != job.params.get(k) for k in ('time', 'interval', 'band', 'nexp')):
            return False
        if endpoint in WINDOWED and not (params['start'] <= job.params['start'] and job.params['end'] <= params['end']):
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
    读同一数据根下该标的与 [job.a, job.b] 相交的 hive 分区（hive.dirs）。"""
    out = []
    if job.endpoint not in _SORT:
        return out
    folders = hive.dirs(hive.dataset_of(job.endpoint, job.params), job.sym, _root(job), job.a, job.b)
    # 逐项只用文件名字符串（os.scandir），命中的才建 Path：pathlib 的 iterdir / suffix / stem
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
            endpoint, params, (a, b) = parsed
            if nodata:
                out.append((a, b, None))
            elif _is_raw(f / name):
                out.append((a, b, f / name))
    return out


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
    if job.params.get('max_dte') is not None:
        cond.append((exp - day).dt.total_days() <= job.params['max_dte'])
    cond.append(right.is_in(sorted(_rights(job.endpoint, job.params))))
    if job.endpoint in WINDOWED:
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
        df = pl.scan_parquet(path).filter(_day_between(lo, hi))
        if raw:
            cond = _scope(job, _ymd_date('date'), _ymd_date('expiration'), pl.col('right'), _clock_of())
            frames.append(df.filter(pl.all_horizontal(cond)))
        else:
            # 口径条件接在视图之后、用视图的列：交易日、到期日、钟点只算一遍（在原始列上过滤再投影要各算两遍，#114）
            clock = pl.col('time' if job.endpoint == 'option-trade-quote' else 'minute')
            cond = _scope(job, pl.col('date'), pl.col('expiration'), pl.col('right'), clock)
            frames.append(research_view(df, job.endpoint, sort=not lazy, where=cond))
    if not frames:
        return None
    if lazy:
        return pl.concat(frames)                            # 不排序：调用方过滤后按自己的键排
    df = pl.concat([f.collect() for f in frames])          # 逐段 collect，峰值只有一段
    return df if raw else df.sort(_SORT[job.endpoint])


def covered_through(job: Job) -> date | None:
    """只判断不写文件：分区里已有的超集能从块起点连续覆盖到哪天；没有可用来源返回 None。供 main 跳过已被超集覆盖的块。"""
    try:
        sources = _sources(job)
        through = _cover(sources, job.a, job.b)[0] if sources else None
    except (OSError, pl.exceptions.PolarsError):
        return None
    return through if through is not None and through >= job.a else None


def index_dirs(paths) -> dict[str, list[str]]:
    """远端清单（相对数据根的路径）按目录分组：目录 → 文件名，给 remote_covered 用（每轮建一次）。"""
    out: dict[str, list[str]] = {}
    for p in paths:
        d, _, name = p.rpartition('/')
        out.setdefault(d, []).append(name)
    return out


def remote_covered(job: Job, rel: str, by_dir: dict[str, list[str]]) -> bool:
    """远端已能推出整块：同分区有本块的月文件 / .nodata，或有区间盖住本块的超集文件（_superset：dte 更大、时间窗更宽、
    call+put；或同规格的年区间文件）。rel 是 job.path 相对数据根的路径。只看文件名，不联网。
    超集的 .nodata 也算：超集整块无数据，子集必然也无。2026-12-03 删 bucket 里被超集覆盖的子集后，队列靠它不重下子集。"""
    d = rel.rpartition('/')[0]
    for name in by_dir.get(d, ()):
        for ext in ('.parquet', '.nodata'):
            if name.endswith(ext):
                parsed = _parse_name(job.sym, name[:-len(ext)])
                if parsed and parsed[2][0] <= job.a and job.b <= parsed[2][1] and _superset(parsed[0], parsed[1], job):
                    return True
                break
    return False


def _store(job: Job, df: pl.DataFrame | pl.LazyFrame | None):
    """整块写 parquet，没有数据写 .nodata。"""
    job.path.parent.mkdir(parents=True, exist_ok=True)
    rows = _rows(df)
    if rows:
        _atomic_parquet(df, job.out, {**PARQUET, 'compression_level': DAILY_ZSTD} if job.endpoint in DAILY else PARQUET)
        job.nodata.unlink(missing_ok=True)
    else:
        job.nodata.touch()
    return rows


def _store_gaps(job: Job):
    """把各日分片记录的损坏片段汇总到 <块>.gaps.json（与 .nodata 一样是覆盖说明，不是数据）。"""
    path = job.path.with_suffix('.gaps.json')
    new = ([g for f in sorted(job.partdir.glob('*.gaps.json')) for g in json.loads(f.read_text(encoding='utf-8'))['gaps']]
           if job.partdir.exists() else [])
    if new:
        _atomic_json({'gaps': new}, path)
    else:
        path.unlink(missing_ok=True)


# ------------------------------------------------------------------ 执行

def mem_available() -> tuple[float, float] | None:
    """(可用, 总) 字节：Linux 读 /proc/meminfo；别处用 psutil（没有就 None，内存闸只按预估合计判）。"""
    try:
        kv = {k: int(v.split()[0]) for k, v in (ln.split(':', 1) for ln in Path('/proc/meminfo').read_text().splitlines())}
        return kv['MemAvailable'] * 1024.0, kv['MemTotal'] * 1024.0
    except (OSError, ValueError, KeyError, IndexError):
        try:
            import psutil
        except ImportError:
            return None
        v = psutil.virtual_memory()
        return float(v.available), float(v.total)


def _trim():
    """把空闲堆还给系统（glibc malloc_trim）：一天的响应释放后 RSS 不回落，MemAvailable 会一直偏低。非 glibc 什么都不做。"""
    try:
        import ctypes
        ctypes.CDLL('libc.so.6').malloc_trim(0)
    except (OSError, AttributeError):
        pass


class MemGate:
    """逐日任务的内存闸（见 MEM_PER_ROW 处的说明）：acquire(预估字节) 在「已放行合计 + 本次 > 预算」或「可用内存 < 下限」
    时等待，但已放行为 0 时总是放行（至少一天在跑，不会卡死）。budget / floor 为 None 时按 mem_available 推。"""

    def __init__(self, budget: float | None = None, floor: float | None = None, probe=mem_available):
        m = probe()
        self.budget = budget if budget is not None else (m[1] * MEM_SHARE if m else float('inf'))
        self.floor = floor if floor is not None else MEM_FLOOR_GB * 1e9
        self.probe, self.used, self.running, self.waits = probe, 0.0, 0, 0
        self._cv = threading.Condition()

    def _blocked(self, n: float) -> bool:
        if self.running == 0:
            return False
        if self.used + n > self.budget:
            return True
        m = self.probe()
        return bool(m and m[0] < self.floor)

    def acquire(self, n: float):
        with self._cv:
            if self._blocked(n):
                self.waits += 1
                while self._blocked(n):
                    self._cv.wait(1.0)          # 可用内存是外部量，定时重查
            self.used += n
            self.running += 1

    def release(self, n: float):
        with self._cv:
            self.used -= n
            self.running -= 1
            self._cv.notify_all()


class DayPool:
    """盘中逐日任务的线程池，按 (块序号, 提交序) 领取：先领到的月块先下完（深度优先）。
    原来用 ThreadPoolExecutor（先进先出）：8 个网络线程同时领块、同时提交日子，提交时争锁让出 GIL，各月的日子交错进队，
    几个月一起慢慢推进。2026-12-01 B2-1 连续三轮都是开跑 25–50 分钟「在下 6–8 块、完成 0 块」（本机替身剖析没复现，
    生产复现），月文件迟迟写不出来，上传与进度都不动，中断时作废的也是这几个月的日分片。按块序号领取后同一时刻
    只有一两块在下，月文件均匀产出。总吞吐不变（仍是服务端 4 个槽）。
    shutdown 与 ThreadPoolExecutor.shutdown() 相同：等已提交的任务跑完；cancel 只取消还没开始的。"""

    def __init__(self, n: int, name: str = 'theta-day'):
        self._heap, self._cv, self._seq, self._closed = [], threading.Condition(), itertools.count(), False
        self._threads = [threading.Thread(target=self._work, name=f'{name}-{i}', daemon=True) for i in range(n)]
        for t in self._threads:
            t.start()

    def submit(self, rank: int, fn, *args) -> Future:
        future = Future()
        with self._cv:
            if self._closed:
                raise RuntimeError('DayPool 已关闭')
            heapq.heappush(self._heap, (rank, next(self._seq), future, fn, args))
            self._cv.notify()
        return future

    def _work(self):
        while True:
            with self._cv:
                while not self._heap and not self._closed:
                    self._cv.wait()
                if not self._heap:
                    return
                _, _, future, fn, args = heapq.heappop(self._heap)
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001  交给 future.result() 的调用方
                future.set_exception(e)

    def shutdown(self):
        with self._cv:
            self._closed = True
            self._cv.notify_all()
        for t in self._threads:
            t.join()


class Downloader:
    """单进程：全部线程共用一个 SDK client（gRPC channel 线程安全）；计数、limits、timings 都在锁内修改。
    解码是 numba nogil、zstd / parquet 写出也放 GIL，所以不用子进程：盘中逐日端点由 slots × OVERSUB 个线程按天并行，
    在途请求数由 thetadatadx 的请求信号量封顶（max_concurrent_requests = 槽数）。"""

    def __init__(self, client, retries: int = 4, log=print, slots: int | None = None):
        if retries < 0:
            raise ValueError('retries 不能为负数')
        slots = SLOTS if slots is None else slots
        if not isinstance(slots, int) or slots < 1:
            raise ValueError('slots 必须至少为 1')
        self.client, self.retries, self.log, self.slots = client, retries, log, slots
        self._days = None                  # run() 期间的逐日线程池
        self._gate = MemGate()             # 逐日任务的内存闸
        self._day_rows: dict[tuple, float] = {}   # (端点, 标的, 参数) → 最近一天的行数（内存闸的预估）
        self.limits = {}
        self.requests = self.retried = self.resumed_parts = self.skipped = 0
        self.timings = dict(request_seconds=0.0, transform_seconds=0.0, write_seconds=0.0)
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
            limit = self.limits.get(key)       # 服务端报"请求太大"后二分学到的块长（天）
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
        # 区间只含周末：EOD 只在交易日生成，不发请求。
        attempts = 0 if _weekend_only(a, b) else self.retries + 1
        if not attempts:
            self._add('skipped')
            df = None
        attempt = drops = 0
        while attempt < attempts:
            try:
                with self._lock:
                    self.requests += 1
                take_gaps()
                with self._measure('request_seconds'):     # 含在 thetadatadx 内排队等槽的时间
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

    def _rows_key(self, job) -> tuple:
        return job.endpoint, job.sym, json.dumps(job.params, sort_keys=True)

    def _day_est(self, job) -> float:
        """一天的内存预估（字节）：本进程最近下过的同类一天的行数；没有就读本块已落盘日分片的元数据取最大行数；
        都没有（一轮里头一回下这个标的）按「预算 ÷ 槽数」，即最多槽数那么多天并行，槽照样占满。"""
        key = self._rows_key(job)
        with self._lock:
            rows = self._day_rows.get(key)
        if rows is None and job.partdir.exists():
            import pyarrow.parquet as pq
            got = []
            for f in job.partdir.glob('*.parquet'):
                try:
                    got.append(pq.read_metadata(f).num_rows)
                except (OSError, ValueError):
                    pass
            if got:
                rows = float(max(got))
                with self._lock:
                    self._day_rows[key] = rows
        if rows is None:
            return self._gate.budget / self.slots if self._gate.budget != float('inf') else 0.0
        return rows * MEM_PER_ROW_BY.get(job.endpoint, MEM_PER_ROW)

    def _fetch_day(self, job, d):
        """盘中端点的一天：落一个 .parts 分片（已有的分片跳过）。过内存闸，下完记下行数作为同类下一天的预估。"""
        part = job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet'
        if (part.exists() and _is_raw(part)) or part.with_suffix('.nodata').exists():
            self._add('resumed_parts')
            return
        est = self._day_est(job)
        self._gate.acquire(est)
        try:
            df = self._call(job, d, d, checkpoint=True)
            if df is not None:
                with self._lock:
                    self._day_rows[self._rows_key(job)] = float(df.height)
            del df
        finally:
            self._gate.release(est)
            _trim()

    def _daily(self, job, start, rank: int = 0) -> list[pl.LazyFrame]:
        """下载缺的日分片，返回按日期排好的分片扫描，不把整月装进内存。
        每天一个线程任务：DayPool 按块序号 rank 领取，先领到的块先下完；最后一个月块的日子也分到全部线程，批尾不空槽。"""
        days = [start + timedelta(days=i) for i in range((job.b - start).days + 1)]
        if self._days is None:
            for d in days:
                self._fetch_day(job, d)
        else:
            failed = threading.Event()       # 一天失败后还没开始的日子直接放弃（会话失效时它们必然再错），只等在途的收尾

            def task(d):
                if failed.is_set():
                    return
                try:
                    self._fetch_day(job, d)
                except BaseException:
                    failed.set()
                    raise
            futures = [self._days.submit(rank, task, d) for d in days]
            error = None
            for future in futures:
                try:
                    future.result()
                except Exception as e:  # noqa: BLE001  取消还没开始的日子（会话失效时它们必然再错），抛第一个错误
                    error = error or e
                    for rest in futures:
                        rest.cancel()
            if error is not None:
                raise error
        days, d = [], start
        while d <= job.b:
            part = job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet'
            if part.exists():
                days.append(pl.scan_parquet(part))
            d += timedelta(days=1)
        return days

    def _prepare(self, job, rank: int = 0):
        if job.endpoint in DAILY:
            frames = self._daily(job, job.a, rank)
            return pl.concat(frames) if frames else None    # 类型改变必须报错，不能静默重写供应商类型
        df = self._call(job, job.a, job.b)
        return None if df is None or df.is_empty() else df

    def _finish(self, job, df, t0):
        with self._measure('write_seconds'):
            return self._save(job, df, t0)

    def _save(self, job, df, t0):
        rows = _store(job, df)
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

    def run(self, jobs: list[Job], workers: int = 2, writers: int | None = None) -> dict:
        if not isinstance(workers, int) or workers < 1:
            raise ValueError('workers 必须至少为 1；它只控制本地写盘流水线')
        # 写盘（zstd 19）并行：默认与网络槽数相同；在途结果只有 workers 个，多于它的写盘线程用不上
        writers = min(workers, self.slots if writers is None else writers)
        if writers < 1:
            raise ValueError('writers 必须至少为 1')
        unique = {}
        for job in jobs:
            key = job.out.resolve()
            if key in unique and job != unique[key]:
                raise ValueError(f'冲突的任务输出路径：{key}')
            unique[key] = job
        todo = [j for j in unique.values() if not j.done()]
        stats = {'ok': 0, 'rows': 0, 'fail': [], 'cached': len(unique) - len(todo), 'stopped': 0}
        self.log(f'{len(unique)} 块，已缓存 {stats["cached"]}，待下 {len(todo)}'
                 f'（网络并发={self.slots}，流水线={workers}，写盘线程={writers}）')
        t0 = time.monotonic()
        from tdxclient import Meter, diagnose
        meter = getattr(self.client, 'meter', None)
        meter = meter if isinstance(meter, Meter) else None      # 测试里的替身客户端没有计量
        first = meter.snapshot() if meter else None
        quiet = threading.Event()

        def report():
            prev = first
            while not quiet.wait(DIAG_EVERY):
                cur = meter.snapshot()
                self.log(diagnose(prev, cur))
                prev = cur
        if meter:
            threading.Thread(target=report, name='theta-diag', daemon=True).start()
        before = self.requests, self.retried, self.resumed_parts, self.skipped
        timing_before = self.timings.copy()
        mutex = threading.Lock()
        queue = iter(todo)
        taken = [0]
        stop = threading.Event()
        inflight = threading.BoundedSemaphore(workers)   # 内存里待写盘的结果数上限（EOD / OI 等整块 DataFrame），控制内存
        # 盘中端点的结果是盘上日分片（zstd 1）的惰性拼接，不占内存：拿到就放开 inflight 去领下一块，
        # zstd 19 压成月文件交给写盘池在后台做，网络不等压缩（解耦，2026-12-01）。积压上限只防分片把盘撑满。
        backlog = threading.BoundedSemaphore(writers * BACKLOG)
        touched = set()                                  # 写过月文件的 COMPACT 年目录，全部写完后并成区间文件
        def failure(job, error):
            with mutex:
                stats['fail'].append((job.sym, job.a, job.b, f'{type(error).__name__} {str(error)[:200]}'))
            self.log(f'FAIL {job.sym} {job.a}..{job.b} {_kind(error)}: {str(error)[:160]}')
        def written(job, future, held):
            (inflight if held else backlog).release()
            try:
                _, rows, seconds = future.result()
            except Exception as error:
                failure(job, error)
                return
            with mutex:
                stats['ok'] += 1
                stats['rows'] += rows
                count = stats['ok'] + len(stats['fail'])
                if hive.dataset_of(job.endpoint, job.params) in hive.COMPACT:
                    touched.add(job.path.parent)
            self.log(f'[{count}/{len(todo)}] {job.sym} {job.a}..{job.b} rows={rows} {seconds:.1f}s')
        def fetcher(pool):
            # 每个网络线程依次领取任务；同一时刻在途请求数由 thetadatadx 的请求信号量兜底。
            while not stop.is_set():
                with mutex:
                    job = next(queue, None)
                    if job is None:
                        return
                    taken[0] += 1
                    rank = taken[0]
                inflight.acquire()      # 先占结果名额再请求：内存结果 workers=1 时下载与写盘严格串行
                try:
                    started = time.monotonic()
                    df = self._prepare(job, rank)
                except Exception as error:
                    inflight.release()
                    failure(job, error)
                    if _kind(error) in ('denied', 'session'):
                        stop.set()
                    continue
                held = not (job.endpoint in DAILY and (df is None or isinstance(df, pl.LazyFrame)))
                if not held:
                    backlog.acquire()   # 只有压缩积压到上限才会等这里；正常时立刻领下一块
                    inflight.release()
                pool.submit(self._finish, job, df, started).add_done_callback(
                    lambda f, job=job, held=held: written(job, f, held))
        if any(j.endpoint in DAILY for j in todo):
            self._days = DayPool(self.slots * OVERSUB)
        try:
            with ThreadPoolExecutor(max_workers=writers, thread_name_prefix='theta-write') as pool:
                fetchers = [threading.Thread(target=fetcher, args=(pool,), name=f'theta-net-{i}')
                            for i in range(min(self.slots * OVERSUB, len(todo)))]
                for thread in fetchers:
                    thread.start()
                for thread in fetchers:
                    thread.join()
        finally:
            quiet.set()
            if self._days is not None:
                self._days.shutdown()
                self._days = None
        for folder in sorted(touched):
            try:
                hive.compact(folder, self.log)
            except (OSError, ValueError, pl.exceptions.PolarsError) as error:   # 月文件照样能读，下次再并
                self.log(f'WARN 合并 {folder} 失败，月文件保留：{type(error).__name__} {str(error)[:200]}')
        if stop.is_set():
            stats['stopped'] = len(todo) - taken[0]
        stats.update(requests=self.requests - before[0], retries=self.retried - before[1],
                     resumed_parts=self.resumed_parts - before[2],
                     skipped=self.skipped - before[3], seconds=time.monotonic() - t0)
        stats.update({stage: elapsed - timing_before[stage] for stage, elapsed in self.timings.items()})
        self.log(f'完成 {stats["ok"]} 块 {stats["rows"]} 行，失败 {len(stats["fail"])}，请求 {stats["requests"]} 次，'
                 f'免请求周末段 {stats["skipped"]} 个，{stats["seconds"]:.1f}s')
        if stats['requests']:
            self.log(f'阶段耗时：SDK 请求 {stats["request_seconds"]:.2f}s，'
                     f'本地整理 {stats["transform_seconds"]:.2f}s，写盘 {stats["write_seconds"]:.2f}s（阶段可能重叠）')
        if meter:
            self.log('全程' + diagnose(first, meter.snapshot()))
        return stats


def check_tier(client, tier: str = TIER):
    """账户实际档位低于声明档位时退出：否则会按错误的起点和并发发请求。"""
    have = getattr(client, 'options_subscription', None)
    if isinstance(have, int) and have < TIERS[tier][0]:
        names = {code: name for name, (code, _, _) in TIERS.items()}
        raise SystemExit(f'账户期权订阅为 {names.get(have, have)}，低于声明的 {tier}；改 --tier 或 THETADATA_TIER')
    return client


def make_client(tier: str = TIER):
    """一个进程一个 client，全部线程共用：tdxclient.Client（thetadatadx，Rust 解码，输出还原成官方 SDK 原始格式）。"""
    global _CLIENT
    with _CLIENT_MUTEX:
        if _CLIENT is None:
            import tdxclient
            _CLIENT = tdxclient.Client(ENV, slots=TIERS[tier][2])
        return check_tier(_CLIENT, tier)


def load_range(endpoint: str, sym: str, start: date, end: date, params: dict | None = None,
               cache: Path | None = None, client=None, log=None,
               download: bool = True, raw: bool = False) -> pl.DataFrame:
    """读原始缓存，按需生成内存视图；download=False 严格离线，raw=True 保留供应商列。
    原始超集只在内存复用，不写目标子集。缺失数据下载失败即报错。"""
    params = params or {}
    start, end = max(start, FIRST), min(end, last_complete_day())
    empty = lambda: pl.DataFrame() if raw else pl.DataFrame(schema=SCHEMAS[endpoint])
    if start > end:
        return empty()
    spliced = splice(sym, start, end, lambda s, a, b: load_range(endpoint, s, a, b, params, cache, client, log,
                                                                 download, raw), empty)
    if spliced is not None:                     # 改名接续：META 启用日前读 FB（RENAMES）
        return spliced
    jobs = plan_series(endpoint, [sym], start, _month_end(end), params, cache)
    frames = []
    for job in jobs:
        lo, hi = max(start, job.a), min(end, job.b)
        through, used = _cover(_sources(job), lo, hi)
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

    def one(s, lo, hi):
        try:
            return load_cached(endpoint, s, params, lo, hi, cache, lazy)
        except FileNotFoundError:
            return None
    blank = lambda: pl.DataFrame(schema=SCHEMAS[endpoint]).lazy() if lazy else pl.DataFrame(schema=SCHEMAS[endpoint])
    spliced = splice(sym, a, end or last_complete_day(), one, blank)
    if spliced is not None:                     # 改名接续：META 启用日前读 FB（RENAMES）
        return spliced
    job = Job(endpoint, sym, a, end or last_complete_day(),
              hive.path(hive.dataset_of(endpoint, params), sym, '_read.parquet', a.year, a.month,
                        root_of(cache)), params)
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


# --plan 估算：每天的合约数（到期 ≤ 10 天，call+put，取 2026-08 的上沿）与 Parquet 每行字节
# （2026-10-08 实测，zstd level 19：SPY 1 分钟报价 4.94 B/行；IWM 期权 EOD 16.9 B/行，按 19 留余量）。只用于排期，不影响下载。
CONTRACTS_PER_DAY = {'IWM': 1461, 'SPY': 2986, 'QQQ': 3132, 'RUTW': 2434, 'SPXW': 4548}
BYTES_PER_ROW = {'option-quote': 4.94, 'option-at-time': 5.3, 'option-trade-quote': 13.0, 'option-greeks1': 12.0,
                 'option-quote-band': 5.9, 'option-greeks-eod': 60.0}   # Greeks EOD 约 40 列，粗估       # 1 秒实测 314 MB / 5361 万行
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
    if job.endpoint in ('option-quote', 'option-greeks1'):
        start, end = (datetime.strptime(job.params[k], '%H%M') for k in ('start', 'end'))
        step = {'1m': 1, '5m': 5, '10m': 10, '15m': 15, '30m': 30, '1h': 60}.get(job.params['interval'], 1)
        per_day = int((end - start).total_seconds() // 60 // step) + 1
    elif job.endpoint == 'option-quote-band':
        start, end = (datetime.strptime(job.params[k], '%H%M') for k in ('start', 'end'))
        secs = int((end - start).total_seconds()) + 1
        # 2026-11-30 实测 QQQ ±3% 最近 2 到期：每天 108–128 个合约；tick 每合约每天的行数约是 1 秒的 6 倍（中位 13.9 万）
        contracts = 60 * (job.params.get('nexp') or 2) if job.params.get('band') else contracts
        per_day = secs * (6 if job.params['interval'] == 'tick' else 1)
    elif job.endpoint == 'option-trade-quote':
        per_day = 30                     # 2024 年 QQQ dte2 一天 30 万行、约 1 万个合约量级，粗按每合约每天 30 笔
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
    ap.add_argument("targets", nargs="+", help="标的列表，期权可写 SYM:DTE 单独指定 max_dte（trade_quote 可写 SYM:all 不限）；events 模式为事件文件路径")
    ap.add_argument('--tier', default=TIER, choices=list(TIERS),
                    help=f'订阅档，决定历史起点与请求槽数；默认取 THETADATA_TIER（当前 {TIER}）')
    ap.add_argument('--slots', type=int, default=None, help='网络并发，默认等于订阅档的账户并发，不能超过它')
    ap.add_argument("--start", type=date.fromisoformat, default=None, help='默认订阅档的历史起点')
    ap.add_argument("--end", type=date.fromisoformat, default=None)
    ap.add_argument("--max-dte", type=int, default=None)
    ap.add_argument("--strike-range", type=int, default=None, help="只要 ATM 附近 N 个行权价（服务端过滤）")
    ap.add_argument("--right", default="both", choices=["both", "call", "put"])
    ap.add_argument('--interval', default='1m', help='option-quote / option-greeks1 的间隔：1m、1s、tick（Standard 起才有 1m 以下）')
    ap.add_argument('--window', default='0930-1600', help='option-quote / option-trade-quote / option-greeks1 的美东时间窗 HHMM-HHMM，含两端')
    ap.add_argument('--band', type=int, default=None, help='option-quote-band：只取 ATM ±band%% 的行权价（不给就是全链）')
    ap.add_argument('--nexp', type=int, default=None, help='option-quote-band：只取最近 N 个到期日（不给就是 max_dte 内全部）')
    ap.add_argument('--times', type=_hhmm, nargs='+', default=None, help='option-at-time 的美东时点 HHMM，每个时点一套文件')
    ap.add_argument('--newest-first', action='store_true', help='从近往远下载（时间不够时先保住最近几年）')
    ap.add_argument('--workers', type=int, default=None,
                    help='已下载待写盘的结果上限，默认 槽数 × OVERSUB（让解码与下一个请求重叠）；网络并发见 --slots')
    ap.add_argument('--writers', type=int, default=None,
                    help='并行写盘（zstd 19 压缩）的线程数，默认 = 网络并发槽数，不超过 --workers')
    ap.add_argument('--retries', type=int, default=4, help='每个分片的瞬时错误重试次数')
    ap.add_argument("--cache", type=Path, default=None, help='hive 数据根，默认 data/extra（单测用临时目录）')
    ap.add_argument('--partial', action='store_true',
                    help='按 --start/--end 原样切块（月内短块，起点不取整、末月不必走完）；必须配 --cache 写单独的数据根')
    ap.add_argument("--plan", action="store_true", help="只列出要下的块与估算，不联网")
    ap.add_argument('--skip-remote', type=Path, default=None,
                    help='文本文件，每行一个相对数据根的路径（远端已有的文件）：月文件、.nodata 或同分区盖住它的超集在列的块当已完成，不下载。'
                         '给云端队列用（本地已释放、远端有）；EOD / OI 这类会并成年区间文件的数据集要先把远端文件拉回本地')
    ap.add_argument('--zstd-level', type=int, default=None,
                    help='盘中月文件的 zstd 级别（默认 19；云端队列用 3 再并行重压成 19）；EOD / OI 始终 19')
    a = ap.parse_args(argv)
    if a.zstd_level is not None:
        if not 1 <= a.zstd_level <= 22:
            ap.error('zstd-level 必须在 1..22')
        global DAILY_ZSTD
        DAILY_ZSTD = a.zstd_level
    first, tier_slots = TIERS[a.tier][1:]
    slots = tier_slots if a.slots is None else a.slots
    if not 1 <= slots <= tier_slots:
        ap.error(f'slots 必须在 1..{tier_slots}（{a.tier} 档账户并发）')
    a.start = a.start or first
    a.workers = slots * OVERSUB if a.workers is None else a.workers
    if a.workers < 1 or a.retries < 0 or (a.writers is not None and a.writers < 1):
        ap.error('workers >= 1、writers >= 1、retries >= 0')
    if a.max_dte is not None and a.max_dte <= 0:
        ap.error('max-dte 必须大于 0（SDK 将 0 解释为不限制）')
    if a.strike_range is not None and a.strike_range <= 0:
        ap.error('strike-range 必须大于 0')
    if a.end is not None and a.start > a.end:
        ap.error('start 不能晚于 end')
    if a.partial and a.cache is None:
        ap.error('--partial 必须配 --cache（月内短块与整月文件同名，只能写进单独的数据根）')
    if a.endpoint == 'events' and len(a.targets) != 1:
        ap.error('events 只接受一个事件文件')
    if a.endpoint == 'put-eod' and (a.strike_range is not None or a.right != 'both'):
        ap.error('put-eod 不接受 --strike-range / --right（文件名不区分）')
    if a.endpoint == 'option-oi' and a.strike_range is not None:
        ap.error('option-oi 不接受 --strike-range（SDK 不支持）')
    if a.endpoint == 'option-at-time' and not a.times:
        ap.error('option-at-time 必须给 --times HHMM ...')
    window = re.fullmatch(r'(\d{4})-(\d{4})', a.window)
    if a.endpoint in WINDOWED:
        if not window or window[1] > window[2]:
            ap.error('--window 必须是 HHMM-HHMM 且起点不晚于终点')
        _hhmm(window[1]), _hhmm(window[2])
        if not re.fullmatch(r'\d+(?:ms|[smh])|tick', a.interval):
            ap.error('--interval 形如 1m / 5m / 1h / 1s / 100ms / tick')
    params = {"max_dte": a.max_dte, "strike_range": a.strike_range, "right": a.right}
    if a.endpoint == 'put-eod':
        params = {"max_dte": a.max_dte}     # put-eod 的任务身份只有 max_dte，与 sellput/options.py 一致
    elif a.endpoint == 'option-oi':
        params = {"max_dte": a.max_dte, "right": a.right}
    elif a.endpoint in ('option-quote', 'option-greeks1'):
        params.update(interval=a.interval, start=window[1], end=window[2])
    elif a.endpoint == 'option-trade-quote':
        params.update(start=window[1], end=window[2])
    elif a.endpoint == 'option-quote-band':
        params.update(interval=a.interval, start=window[1], end=window[2], band=a.band, nexp=a.nexp)
    variants = [{**params, 'time': t} for t in a.times] if a.endpoint == 'option-at-time' else [params]
    if a.endpoint == "events":
        jobs = plan_events(Path(a.targets[0]), params, root_of(a.cache))
    else:
        jobs = []
        for target in a.targets:
            sym, _, dte = target.partition(':')
            if not sym:
                ap.error(f'{target!r}：缺标的代码（空代码会写到缓存根目录）')
            for variant in variants:
                p = dict(variant)
                if dte == 'all':
                    if a.endpoint not in UNLIMITED_DTE:
                        ap.error(f'{target}：SYM:all（不限到期日）只给 {sorted(UNLIMITED_DTE)}，报价类单日全链过大')
                    p['max_dte'] = None
                elif dte:
                    if not dte.isdigit() or int(dte) <= 0:
                        ap.error(f'{target}：SYM:DTE 的 DTE 必须是正整数，或 all')
                    p['max_dte'] = int(dte)
                if a.endpoint == 'put-eod' and p['max_dte'] is None:
                    ap.error(f'{target}：put-eod 必须给 --max-dte 或写成 SYM:DTE')
                if a.endpoint in INTRADAY and p['max_dte'] is None and dte != 'all':
                    ap.error(f'{target}：{a.endpoint} 必须给 --max-dte 或写成 SYM:DTE（不限到期日的单日全链过大）')
                jobs += plan_series(a.endpoint, [sym], a.start, a.end or last_complete_day(), p, a.cache, first,
                                    **({'partial': True} if a.partial else {}))
    if a.newest_first:
        jobs.sort(key=lambda j: j.a, reverse=True)
    if a.skip_remote is not None:
        by_dir = index_dirs(a.skip_remote.read_text(encoding='utf-8').split())
        root = root_of(a.cache)
        remote = [j for j in jobs if j.path.is_relative_to(root)
                  and remote_covered(j, j.path.relative_to(root).as_posix(), by_dir)]
        if remote:
            print(f'{len(remote)} 块远端已有（--skip-remote），不下载')
        gone = {id(j) for j in remote}
        jobs = [j for j in jobs if id(j) not in gone]
    todo = [j for j in jobs if not j.done()]
    # hive 分区只放超集：本地已有能推出整块的超集（如有 dte120 时要 dte50），不再下载子集写进分区
    covered = [j for j in todo if covered_through(j) == j.b]
    todo = [j for j in todo if j not in covered]
    jobs = [j for j in jobs if j not in covered]
    if covered:
        print(f'{len(covered)} 块可由 hive 里已有的超集推出，不下载')
    if a.plan:
        print(f'{len(jobs)} 块，已缓存 {len(jobs) - len(todo)}，待下载原始数据 {len(todo)}；'
              f'订阅档 {a.tier}（起点 {first}），网络并发={slots}，流水线={a.workers}')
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
        stats = Downloader(client, retries=a.retries, log=log, slots=slots).run(jobs, a.workers, a.writers)
    return 1 if stats["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
