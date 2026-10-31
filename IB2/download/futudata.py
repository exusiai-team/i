"""富途 OpenAPI 历史 1 分钟 K 线（美股股票 / ETF，含盘前盘后，不复权）→ data/extra/ohlc_1m/（hive 分区，同步到 HF bucket）。

  data/extra/ohlc_1m/underlying=<SYM>/year=YYYY/<SYM>_ohlc_1m_ext_YYYYMM-YYYYMM.parquet
  按月下载、先写月文件 <SYM>_ohlc_1m_ext_YYYYMM（该月确认没有数据写同名 .nodata），写完由 hive.compact 并进该年的区间文件。

原样保存 request_history_kline(fields=ALL) 返回的全部列、类型和行序（code、name、time_key 字符串为美东时间等），
不改名、不转换；zstd 19 落盘。只下整月（--through 月及以前，默认上个月），已有文件或 .nodata 的月份跳过。

需要本机开着 OpenD（127.0.0.1:11111）。富途的限制（2026-10-22 实测 / 文档）：
  - 分钟 K 线提供最近 8 年；不支持美股指数（.SPX 等）。
  - 历史 K 线额度：7 天内请求过的不同股票数（本账户 100）；同一股票重复请求不再扣。
  - 每 30 秒最多 60 次请求（翻页的后续页不计）；超了返回"获取历史K线频率太高"。
  - 耗时几乎全在等服务器（QQQ 一个月 2 万行约 7 s，本地 CPU 0.16 s）；服务端吞吐随并发线性涨、单次耗时基本不变。
    所以按自然季度一次请求（拆成月文件写），并发 40：2026-10-22 QQQ / SOXL / IWM 243 个标的月，
    逐月 × 12 线程 0.50 s/个（卡在每秒 2 次的频率上限）→ 季度 × 40 线程 0.196 s/个，峰值 RSS 2.3 GB；
    季度 × 24 线程 0.33 s、4 个月 × 44 线程 0.206 s（3.2 GB）、6 个月 × 40 线程 0.240 s（4.3 GB）都不更好。
    本地开销（转表、zstd 19 写盘）每月 < 0.1 s。全部 60 个标的 × 81 个月约 16 分钟。

python download/futudata.py ohlc-1m [SYM ...] [--start 2020-01] [--through 2026-09] [--workers 40] [--plan]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hive
from paths import EXTRA

DATASET = 'ohlc_1m'
PARQUET = dict(compression='zstd', compression_level=19)
# 期权 hive 的 66 个标的去掉指数（富途不支持）与 FB（2021-06 改名 META）
SYMS = ('AAPL AMD AMZN ARKK AVGO BA BABA BAC COIN EEM EWZ FXI GDX GLD GME GOOGL HOOD HYG IBIT INTC IWM JPM KRE LLY MARA '
        'META MRNA MSFT MSTR MU NFLX NIO NKE NVDA ORCL PFE PLTR PYPL QQQ SLV SMCI SMH SNAP SOFI SOXL SOXX SPY SQQQ TLT '
        'TQQQ TSLA TSLL UNH USO UVXY WMT XBI XLE XLF XOM').split()
RATE = (55, 30.0)          # 每 30 s 至多 55 次（富途上限 60；本地计时与服务端有偏差，16 线程配 58 次时仍被拒过）
WORKERS = 40               # 季度请求 × 40 线程：约每秒 1.7 次请求，贴近 RATE；峰值 RSS 约 2.3 GB（见模块说明）
RETRIES = 6

log = logging.getLogger('futudata')


def month_path(sym: str, y: int, m: int, root: Path = EXTRA) -> Path:
    return hive.path(DATASET, sym, f'{sym}_ohlc_1m_ext_{y}{m:02d}.parquet', y, m, root)


def months(start: tuple[int, int], through: tuple[int, int]) -> list[tuple[int, int]]:
    out, (y, m) = [], start
    while (y, m) <= through:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_bounds(y: int, m: int) -> tuple[date, date]:
    nxt = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return date(y, m, 1), nxt - timedelta(days=1)


def covered(sym: str, root: Path = EXTRA) -> set[tuple[int, int]]:
    """已有的月份：月文件、hive.compact 并成的区间文件（YYYYMM-YYYYMM）与 .nodata 覆盖的 (年, 月)。"""
    out = set()
    for f in hive.files(DATASET, sym, root=root, pattern=f'{sym}_ohlc_1m_ext_*'):
        s = hive.span(f.name)
        if s and s[0] == f'{sym}_ohlc_1m_ext':
            ym = s[1]
            while ym <= s[2]:
                out.add(divmod(ym, 100))
                ym = hive.next_month(ym)
    return out


def todo(syms, start, through, root: Path = EXTRA) -> list[tuple[str, tuple]]:
    """还没下的月份（月文件、区间文件、.nodata 都没覆盖），按（标的，自然季度）成组：[(标的, ((年, 月), …))]，一组一次请求。"""
    out = []
    for s in syms:
        group, key, have = [], None, covered(s, root)
        for y, m in months(start, through):
            if (y, m) in have:
                continue
            if (y, (m - 1) // 3) != key and group:
                out.append((s, tuple(group)))
                group = []
            key = (y, (m - 1) // 3)
            group.append((y, m))
        if group:
            out.append((s, tuple(group)))
    return out


def request_range(ms: tuple) -> tuple[date, date]:
    """一组月份的请求区间：起点固定在该季度第一天，终点到最后一个月月底。
    服务器按请求起点决定半天市盘后的补位到几点（QQQ 2023-07-03：从 07-01 起请求有 16:01–17:00 的 60 根零成交补位，
    从 05-01 起没有），起点按季度对齐后与逐月请求逐值相同（2026-10-22 QQQ / SOXL / IWM 2020-01 → 2026-09 全部 243 个标的月）。"""
    (y, m), last = ms[0], ms[-1]
    return date(y, (m - 1) // 3 * 3 + 1, 1), month_bounds(*last)[1]


class RateLimiter:
    """滑动窗口：任意 per 秒内至多 n 次 acquire。线程安全；clock / sleep 可注入（单测）。"""

    def __init__(self, n: int, per: float, clock=time.monotonic, sleep=time.sleep):
        self.n, self.per, self.clock, self.sleep = n, per, clock, sleep
        self.ts: deque[float] = deque()
        self.lock = threading.Lock()

    def acquire(self):
        while True:
            with self.lock:
                now = self.clock()
                while self.ts and now - self.ts[0] >= self.per:
                    self.ts.popleft()
                if len(self.ts) < self.n:
                    self.ts.append(now)
                    return
                wait = self.per - (now - self.ts[0])
            self.sleep(wait)


def fetch(q, sym: str, a: date, b: date, limiter: RateLimiter, retries: int = RETRIES, sleep=time.sleep) -> pl.DataFrame:
    """一个标的 [a, b] 的 1 分钟 K 线（含盘前盘后、不复权），pandas → polars 原样。
    max_count=None：一次取完（一个季度约 6 万行），实测与按 1000 行翻页同样快，且只占一次频率额度。"""
    from futu import AuType, KL_FIELD, KLType, RET_OK
    for i in range(retries):
        limiter.acquire()
        ret, data, _ = q.request_history_kline(f'US.{sym}', start=a.isoformat(), end=b.isoformat(), ktype=KLType.K_1M,
                                               autype=AuType.NONE, fields=[KL_FIELD.ALL], max_count=None,
                                               extended_time=True)
        if ret == RET_OK:
            return pl.from_pandas(data)
        msg = str(data)
        if '额度' in msg or '不支持' in msg:          # 额度用完、标的不支持：重试没用
            raise RuntimeError(f'{sym} {a} → {b}: {msg}')
        wait = 30.0 if '频率' in msg else 2.0 ** i
        log.warning('%s %s → %s 第 %d 次失败（%s），%.0f s 后重试', sym, a, b, i + 1, msg, wait)
        sleep(wait)
    raise RuntimeError(f'{sym} {a} → {b}: 重试 {retries} 次仍失败')


def save(df: pl.DataFrame | None, p: Path):
    """先写临时文件再改名：中途中断不留半个文件。df 为 None 写 .nodata。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    if df is None:
        p.with_suffix('.nodata').touch()
        return
    tmp = p.with_name(p.name + '.tmp')
    df.write_parquet(tmp, **PARQUET)
    os.replace(tmp, p)


def split_months(df: pl.DataFrame) -> dict[tuple[int, int], pl.DataFrame]:
    """按 time_key 的年月切开，保持原行序（time_key 是 'YYYY-MM-DD HH:MM:SS' 字符串）。"""
    if not df.height:
        return {}
    key = pl.col('time_key').str.slice(0, 4).cast(pl.Int32) * 100 + pl.col('time_key').str.slice(5, 2).cast(pl.Int32)
    parts = df.with_columns(_ym=key).partition_by('_ym', as_dict=True, maintain_order=True, include_key=False)
    return {divmod(k[0], 100): v for k, v in parts.items()}


def download(q, jobs, workers: int = WORKERS, limiter: RateLimiter | None = None, root: Path = EXTRA) -> dict:
    """并发下载 jobs = todo(...) 的（标的，季度里缺的月份），一组一次请求、切成月文件；只写缺的月份，空月写 .nodata。
    共用一个 OpenQuoteContext（实测与每线程一个连接一样快）。返回 {ok, nodata, rows}。"""
    limiter = limiter or RateLimiter(*RATE)
    stats = {'ok': 0, 'nodata': 0, 'rows': 0}
    total = sum(len(ms) for _, ms in jobs)
    done, t0 = 0, time.perf_counter()

    def one(j):
        s, ms = j
        parts = split_months(fetch(q, s, *request_range(ms), limiter))
        out = []
        for y, m in ms:
            df = parts.get((y, m))
            save(df, month_path(s, y, m, root))
            out.append(0 if df is None else df.height)
        return out

    with ThreadPoolExecutor(workers) as ex:
        for k, fut in enumerate(as_completed([ex.submit(one, j) for j in jobs]), 1):
            for n in fut.result():
                stats['ok' if n else 'nodata'] += 1
                stats['rows'] += n
                done += 1
            if k % 20 == 0 or k == len(jobs):
                dt = time.perf_counter() - t0
                log.info('%d / %d 个标的月，%d 行，%.0f s（每个 %.3f s）', done, total, stats['rows'], dt, dt / done)
    for folder in sorted({month_path(s, y, m, root).parent for s, ms in jobs for y, m in ms}):
        hive.compact(folder, log.info)       # 月文件并进该年的区间文件（当年每月重写）
    return stats


def _ym(s: str) -> tuple[int, int]:
    y, m = s.split('-')
    return int(y), int(m)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('ohlc-1m', help='1 分钟 K 线')
    p.add_argument('syms', nargs='*', default=list(SYMS))
    p.add_argument('--start', default='2020-01')
    t = date.today().replace(day=1) - timedelta(days=1)
    p.add_argument('--through', default=f'{t.year}-{t.month:02d}', help='下到哪个月（含），默认上个月')
    p.add_argument('--workers', type=int, default=WORKERS)
    p.add_argument('--root', type=Path, default=EXTRA)
    p.add_argument('--plan', action='store_true', help='只列要下的月份，不联网')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    for name in ('futu', 'FTLog'):
        logging.getLogger(name).setLevel(logging.WARNING)
    jobs = todo([s.upper() for s in args.syms], _ym(args.start), _ym(args.through), args.root)
    log.info('要下 %d 个标的月、%d 次请求（%s → %s）', sum(len(ms) for _, ms in jobs), len(jobs), args.start, args.through)
    if args.plan or not jobs:
        return 0
    from futu import OpenQuoteContext
    q = OpenQuoteContext(host='127.0.0.1', port=11111)
    try:
        log.info('完成：%s', download(q, jobs, args.workers, root=args.root))
    finally:
        q.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
