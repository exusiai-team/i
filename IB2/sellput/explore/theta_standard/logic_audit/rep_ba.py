"""提速前后不一样的是哪些列、哪些标的，差多少。用法 rep_ba.py 旧run 新run"""
import sys
from collections import Counter

from report_util import db

a, b = sys.argv[1].split(',')
A, B = db(f'prev/{a}'), db(f'prev/{b}')
import json
ks = [json.loads(r[0]) for r in B.execute("select key from unit where err is null").fetchall()]
cond = ' or '.join(f"(sym = '{s}' and date // 10000 = {y})" for _, s, y in ks)
for t in ('bday_q', 'bday_qe', 'xq', 'bday_b1', 'bday_g1'):
    cols = [d[0] for d in A.execute(f'select * from {t} limit 0').description]
    key = [c for c in ('kind', 'src', 'spec', 'spec_a', 'spec_b', 'a', 'b', 'sym', 'date', 'pair', 'chk') if c in cols]
    f = lambda c: {tuple(r[cols.index(k)] for k in key): r for r in c.execute(f'select * from {t} where {cond}').fetchall()}   # noqa: E731
    x, y = f(A), f(B)
    print(f'\n### {t} 键 {key} 旧 {len(x)} 新 {len(y)}')
    print('只在旧', [k for k in x if k not in y][:10], '只在新', [k for k in y if k not in x][:10])
    diff, big, eg = Counter(), Counter(), {}
    for k in x.keys() & y.keys():
        for i, c in enumerate(cols):
            u, v = x[k][i], y[k][i]
            if u != v:
                diff[c] += 1
                if not (isinstance(u, float) and isinstance(v, float) and abs(u - v) <= 1e-9 * max(abs(u), abs(v), 1)):
                    big[c] += 1
                    eg.setdefault(c, (k, u, v))
    print('不同的列', dict(diff))
    print('不只是末位误差的', dict(big))
    for c, e in eg.items():
        print('例', c, e)
