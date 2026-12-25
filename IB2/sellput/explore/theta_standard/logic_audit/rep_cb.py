"""名单里还没补上的整天和成交量：官方文件从上次扫描以后变过没有；变过的打开看这天现在有没有数据。两天的成交量全部重新打开看。只打印计数。"""
import csv
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

import common as C
import rep_s_util as U

con = duckdb.connect()
W = defaultdict(list)
for no, ds, s, d in csv.reader(open(Path(__file__).with_name('left_days.csv'))):
    W[(ds, s, int(d) // 100)].append((no, int(d)))
old = dict(C.KNOWN)
print('旧清单', len(old), '要看', len(W), next(iter(old.items())))
now = {}
for k in sorted({(ds, s, ym // 100) for ds, s, ym in W}):
    pass
for ds in sorted({k[0] for k in W}):
    for r in C.listing(f'extra/{ds}/'):
        now[r[0]] = tuple(r[1:3])
print('现在', len(now), flush=True)
cov = defaultdict(list)
for p in now:
    q = C.parse(p)
    if q and q['ext'] == 'parquet':
        cov[(p.split('/')[1], p.split('/')[2].split('=')[1])].append((q['a'], q['b'], p))
need, c = defaultdict(list), Counter()
for (ds, s, ym), v in W.items():
    fs = [p for a, b, p in cov[(ds, s)] if a <= ym <= b]
    ch = [p for p in fs if p not in old or tuple(old[p])[:2] != now[p]]
    for no, d in v:
        c[(no, ds, '没有文件' if not fs else '文件变过' if ch else '文件没变')] += 1
        for p in (fs if no == 'A3' else ch):
            need[p].append((no, ds, s, d))
for k, n in sorted(c.items()):
    print('CH', *k, n, sep='\t')
print('要下载', len(need), sum(now[p][0] for p in need) / 1e9, 'GB', flush=True)
ps = sorted(p for p in need if now[p][0] < 400e6)
res = defaultdict(list)
for i in range(0, len(ps), 60):
    g = C.fetch_path(ps[i:i + 60], Path('dl'))
    for p, v in g.items():
        ds_ = ','.join(str(x[3]) for x in need[p])
        vol = 'sum(volume)::bigint' if any(x[0] == 'A3' for x in need[p]) else '0'
        r = {a: (n, t) for a, n, t in con.execute(f"select date::int, count(*), {vol} from read_parquet('{v[0]}', hive_partitioning = false) where date::int in ({ds_}) group by 1").fetchall()}
        for x in need[p]:
            res[x].append((p.rsplit('/', 1)[1], *r.get(x[3], (0, 0))))
        Path(v[0]).unlink()
h = Counter()
for x, v in sorted(res.items()):
    n, t = max(a[1] for a in v), max(a[2] for a in v)
    st = ('没有行' if not n else '成交量还是 0' if not t else '成交量有了') if x[0] == 'A3' else ('现在有行' if n else '还是没有')
    h[(x[0], x[1], x[3] if x[0] == 'A3' else '', st)] += 1
    if x[0] == 'A3' or n:
        print('LD', *x, st, len(v), v[:3], sep='\t')
for k, n in sorted(h.items(), key=str):
    print('SUM', *k, n, sep='\t')
