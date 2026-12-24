"""开扫以后 bucket 里又新增、改写、删掉了哪些文件。只打印分类计数。"""
from collections import Counter
from pathlib import Path

import common as C

old = {}
for ln in open(next(Path('prev').rglob('listing.tsv'))):
    p, s, h, u = ln.rstrip('\n').split('\t')
    if p != 'path':
        old[p] = (int(s), h)
new = {r[0]: (int(r[1] or 0), r[2], r[3]) for r in C.listing()}


def cls(p):
    a = p.split('/')
    return '/'.join(a[:4] if a[0] == 'partial' else a[:2]) + ' ' + p.rsplit('.', 1)[-1]


add = [p for p in new if p not in old]
gone = [p for p in old if p not in new]
chg = [p for p in new if p in old and new[p][1] != old[p][1]]
print('原来', len(old), '现在', len(new), '新增', len(add), '删掉', len(gone), '改写', len(chg))
for t, xs in (('新增', add), ('删掉', gone), ('改写', chg)):
    print('\n###', t)
    c, b, last = Counter(), Counter(), {}
    for p in xs:
        k = cls(p)
        c[k] += 1
        b[k] += (new.get(p) or old[p])[0]
        if p in new:
            last[k] = max(last.get(k, ''), str(new[p][2]))
    for k, n in c.most_common(80):
        print(k, n, f'{b[k] / 1e6:.1f} MB', last.get(k, ''))
