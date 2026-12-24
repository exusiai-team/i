"""补漏清单里仍缺的整天：按数据集、日期列标的；另列缺一部分合约的条目数。只打印位置。"""
import json
from collections import defaultdict
from pathlib import Path

import common as C

p = ['_meta/repair/remaining.json', '_meta/repair/gaps.json', '_meta/repair/known_faults.json']
g = C.fetch_path(p, Path('dl'))
print({k: v[1] for k, v in g.items()})
R = json.load(open(g[p[0]][0]))
R = R if isinstance(R, list) else next(v for v in R.values() if isinstance(v, list))
m, spec = defaultdict(set), defaultdict(set)
for x in R:
    a = x['rel'].split('/')
    s = a[1].split('=')[1]
    for d in x.get('days') or [x.get('date')]:
        m[(a[0], str(d).replace('-', ''))].add(s)
        spec[(a[0], x.get('why', ''))].add(s + str(d))
print('仍缺', len(R), {k: len(v) for k, v in spec.items()})
for (ds, d), s in sorted(m.items()):
    s = ' '.join(sorted(s))
    for i in range(0, len(s), 2500):
        print('REM', ds, d, s[i:i + 2500], sep='\t')
