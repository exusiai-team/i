"""#futu 1m：并发与请求粒度对吞吐的影响（QQQ / SOXL，2026 年各月，含盘前盘后）。

python -B bench_conc.py <模式> [并发数]
  span   同一个月按 月 / 周 / 天 请求（串行），看耗时是否与行数成正比
  ctx    N 个月并发：每个线程各开一个 OpenQuoteContext
  share  N 个月并发：共用一个 OpenQuoteContext
"""
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from futu import AuType, KLType, OpenQuoteContext, RET_OK

MONTHS = [(2026, m) for m in range(9, 0, -1)] + [(2025, m) for m in range(12, 0, -1)]


def month_range(y, m):
    a = date(y, m, 1)
    b = (date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1))
    return a, b


def get(q, sym, a, b):
    t = time.perf_counter()
    ret, d, key = q.request_history_kline(sym, start=a.isoformat(), end=b.isoformat(), ktype=KLType.K_1M,
                                          autype=AuType.NONE, max_count=None, extended_time=True)
    assert ret == RET_OK, d
    return len(d), time.perf_counter() - t


def span():
    q = OpenQuoteContext(host='127.0.0.1', port=11111)
    a, b = month_range(2026, 8)
    for name, step in (('月', 31), ('周', 7), ('天', 1)):
        t, n, k = time.perf_counter(), 0, 0
        x = a
        while x <= b:
            y = min(b, x + timedelta(days=step - 1))
            r, _ = get(q, 'US.SOXL', x, y)
            n, k, x = n + r, k + 1, y + timedelta(days=1)
        print(f'SOXL 2026-08 按{name}：{k} 次请求 {n} 行 {time.perf_counter() - t:.2f}s')
    q.close()


def conc(n, shared):
    jobs = [('US.QQQ',) + month_range(*ym) for ym in MONTHS[:n]] + [('US.SOXL',) + month_range(*ym) for ym in MONTHS[:n]]
    local = threading.local()
    one = OpenQuoteContext(host='127.0.0.1', port=11111) if shared else None
    ctxs = []

    def work(j):
        q = one
        if q is None:
            q = getattr(local, 'q', None)
            if q is None:
                q = local.q = OpenQuoteContext(host='127.0.0.1', port=11111)
                ctxs.append(q)
        return get(q, *j)

    t = time.perf_counter()
    with ThreadPoolExecutor(n) as ex:
        res = list(ex.map(work, jobs))
    wall = time.perf_counter() - t
    rows = sum(r for r, _ in res)
    print(f'{"共用" if shared else "各开"} ctx，并发 {n}：{len(jobs)} 个标的月 {rows} 行 {wall:.2f}s，'
          f'每月 {wall / len(jobs):.2f}s，单次请求 {min(s for _, s in res):.1f}–{max(s for _, s in res):.1f}s')
    for q in ctxs + ([one] if one else []):
        q.close()


if __name__ == '__main__':
    mode = sys.argv[1]
    if mode == 'span':
        span()
    else:
        conc(int(sys.argv[2]), mode == 'share')
