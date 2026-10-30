"""#futu 1m：一次请求取多长、开几个并发最快（只量，不落盘；QQQ、SOXL 不另占额度）。

python -B bench_span.py <每次请求的月数> <并发> [<起始年>]   例：bench_span.py 3 12
python -B bench_span.py fields                              fields=ALL 与只取 OHLCV 的单次耗时
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import futudata as fd  # noqa: E402
from futu import AuType, KL_FIELD, KLType, OpenQuoteContext, RET_OK  # noqa: E402

q = OpenQuoteContext(host='127.0.0.1', port=11111)
lim = fd.RateLimiter(*fd.RATE)


def get(sym, a, b, fields=(KL_FIELD.ALL,)):
    for _ in range(5):
        lim.acquire()
        t = time.perf_counter()
        ret, d, _ = q.request_history_kline(f'US.{sym}', start=a.isoformat(), end=b.isoformat(), ktype=KLType.K_1M,
                                            autype=AuType.NONE, fields=list(fields), max_count=None, extended_time=True)
        if ret == RET_OK:
            return len(d), time.perf_counter() - t
        print('retry', sym, a, d, flush=True)
        time.sleep(30)
    raise RuntimeError(d)


if sys.argv[1] == 'fields':
    from datetime import date
    for f in ((KL_FIELD.ALL,), (KL_FIELD.DATE_TIME, KL_FIELD.OPEN, KL_FIELD.HIGH, KL_FIELD.LOW, KL_FIELD.CLOSE, KL_FIELD.TRADE_VOL)):
        for sym in ('QQQ', 'SOXL'):
            n, s = get(sym, date(2025, 3, 1), date(2025, 3, 31), f)
            print(f'{sym} fields={len(f)} 个：{n} 行 {s:.2f}s', flush=True)
    q.close()                 # 不关连接，OpenQuoteContext 的线程会让进程退不出
    sys.exit()

span, workers = int(sys.argv[1]), int(sys.argv[2])
y0 = int(sys.argv[3]) if len(sys.argv) > 3 else 2023
SYMS = sys.argv[4].split(',') if len(sys.argv) > 4 else ['QQQ', 'SOXL']
ms = fd.months((y0, 1), (2026, 9))
jobs = []
import psutil, threading  # noqa: E401,E402
peak = [0]
def watch():  # noqa: E302
    while True:
        peak[0] = max(peak[0], psutil.Process().memory_info().rss)
        time.sleep(0.2)
threading.Thread(target=watch, daemon=True).start()
for sym in SYMS:
    for i in range(0, len(ms), span):
        chunk = ms[i:i + span]
        jobs.append((sym, fd.month_bounds(*chunk[0])[0], fd.month_bounds(*chunk[-1])[1]))
t = time.perf_counter()
with ThreadPoolExecutor(workers) as ex:
    res = list(ex.map(lambda j: get(*j), jobs))
dt = time.perf_counter() - t
rows = sum(r for r, _ in res)
nm = len(SYMS) * len(ms)
print(f'每次 {span} 个月 × 并发 {workers}（{",".join(SYMS)} {y0}-01 起）：{len(jobs)} 次请求 {nm} 个标的月 {rows} 行 {dt:.1f}s，'
      f'每个标的月 {dt / nm:.3f}s，单次 {min(s for _, s in res):.1f}–{max(s for _, s in res):.1f}s，峰值 RSS {peak[0] / 1e9:.2f} GB', flush=True)
q.close()
