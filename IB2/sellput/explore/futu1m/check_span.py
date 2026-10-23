"""#futu 1m：同一段数据按不同请求长度切，逐月行数是否相同；不同的月份把两边差的分钟列出来。

python -B check_span.py <月数A> <月数B> [SYM,...]
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import futudata as fd  # noqa: E402
from futu import AuType, KL_FIELD, KLType, OpenQuoteContext, RET_OK  # noqa: E402

q = OpenQuoteContext(host='127.0.0.1', port=11111)
lim = fd.RateLimiter(*fd.RATE)
SYMS = sys.argv[3].split(',') if len(sys.argv) > 3 else ['QQQ', 'SOXL', 'IWM']
ms = fd.months((2020, 1), (2026, 9))


def get(sym, a, b):
    for _ in range(5):
        lim.acquire()
        ret, d, _ = q.request_history_kline(f'US.{sym}', start=a.isoformat(), end=b.isoformat(), ktype=KLType.K_1M,
                                            autype=AuType.NONE, fields=[KL_FIELD.ALL], max_count=None, extended_time=True)
        if ret == RET_OK:
            return pl.from_pandas(d)
        time.sleep(30)
    raise RuntimeError(d)


def pull(span):
    jobs = [(s, fd.month_bounds(*ms[i])[0], fd.month_bounds(*ms[min(i + span, len(ms)) - 1])[1])
            for s in SYMS for i in range(0, len(ms), span)]
    with ThreadPoolExecutor(40) as ex:
        return pl.concat(list(ex.map(lambda j: get(*j), jobs)))


try:
    a, b = (pull(int(x)) for x in sys.argv[1:3])
finally:
    q.close()
key = ['code', 'time_key']
for name, x in (('A', a), ('B', b)):
    print(name, x.height, '行，重复键', x.height - x.unique(key).height)
ca = a.group_by('code', m=pl.col('time_key').str.slice(0, 7)).len()
cb = b.group_by('code', m=pl.col('time_key').str.slice(0, 7)).len()
d = ca.join(cb, on=['code', 'm'], how='full', coalesce=True, suffix='_b').filter(pl.col('len') != pl.col('len_b')).sort('code', 'm')
print('行数不同的月份：'); print(d)
only_a = a.join(b, on=key, how='anti')
only_b = b.join(a, on=key, how='anti')
print('只在 A 的分钟', only_a.height); print(only_a.select(*key, 'close', 'volume').head(20))
print('只在 B 的分钟', only_b.height); print(only_b.select(*key, 'close', 'volume').head(20))
both = a.join(b, on=key, suffix='_b')
cols = [c for c in a.columns if c not in key]
neq = both.filter(pl.any_horizontal([pl.col(c).ne_missing(pl.col(f'{c}_b')) for c in cols]))
print('两边都有但值不同的分钟', neq.height); print(neq.head(10))
