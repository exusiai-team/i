"""12 月短块：每种规格、每一段的文件数、标的数、大小、最后上传时间；12-23 以后的段都有哪些。只列清单，只读。"""
import re
from collections import defaultdict

import common as C

rows = C.listing('partial/')
seg = defaultdict(lambda: [0, 0, set(), '', ''])
for p, s, h, u in rows:
    m = re.match(r'partial/2026-12/([^/]+)/(\d{4}-\d{4})/([^/]+)/underlying=([^/]+)/', p)
    if not m:
        print('其它', p, s, u)
        continue
    k = (m[1], m[2], m[3], 'nodata' if p.endswith('.nodata') else p.rsplit('.', 1)[1])
    x = seg[k]
    x[0] += 1
    x[1] += s
    x[2].add(m[4])
    x[3] = min(x[3] or u, u)
    x[4] = max(x[4], u)
for k, x in sorted(seg.items()):
    if k[1] >= '1218':
        print(*k, x[0], len(x[2]), f'{x[1] / 1e6:.1f}MB', x[3], x[4], sep='\t')
print('全部段', sorted({k[1] for k in seg}))
k = 0
for p, s, h, u in rows:
    if '/12' in p and any(f'/{a}' in p for a in ('1223-', '1224-', '1228-', '1229-')) and k < 12 and s > 1000:
        print(p, s)
        k += 1
