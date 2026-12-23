"""登记过、现在 bucket 里没有的文件：同标的同月有没有更宽规格的文件顶替；同内容不同名的文件是哪些规格。只读，只打印计数与位置。"""
from collections import Counter, defaultdict
from pathlib import Path

import common as C

rows = C.listing()
size = {r[0]: int(r[1] or 0) for r in rows}
h = {r[0]: r[2] for r in rows}
z = [p for p in size if p.startswith('_meta/zstd3/')]
reg = set()
for i in range(0, len(z), 500):
    for p, v in C.fetch(z[i:i + 500], Path('dl')).items():
        for ln in Path(v[0]).read_text(errors='replace').splitlines():
            a = ln.split('\t')
            if len(a) == 2:
                reg.add(a[0])
        Path(v[0]).unlink(missing_ok=True)
have = defaultdict(list)
for p in size:
    if p.startswith('extra/'):
        q = C.parse(p)
        if q and q['ext'] in ('parquet', 'nodata'):
            q['path'] = p
            have[(q['ds'], q['sym'])].append(q)
gone = sorted(k for k in reg if 'extra/' + k not in size and k not in size)
out, lost = Counter(), []
for k in gone:
    q = C.parse('extra/' + k)
    if not q:
        out[('认不出', '')] += 1
        continue
    c = [x for x in have[(q['ds'], q['sym'])] if x['a'] <= q['a'] and x['b'] >= q['b']]
    w = [x for x in c if x.get('alldte') or (x['dte'] or 0) >= (q['dte'] or 0)]
    if w:
        out[(q['spec'], '有 ' + max(w, key=C.rank)['spec'] + ' ' + max(w, key=C.rank)['ext'])] += 1
    else:
        out[(q['spec'], '没有顶替')] += 1
        lost.append((k, [x['spec'] for x in c]))
print('登记过、已不在', len(gone))
for k, v in out.most_common(40):
    print(v, *k)
print('没有顶替的', len(lost))
for x in lost[:80]:
    print(*x)
by = defaultdict(list)
for p in size:
    if h[p] and size[p] > 0 and p.endswith('.parquet'):
        by[h[p]].append(p)
for v in by.values():
    if len(v) > 1:
        print('同内容', size[v[0]], *[p.split('/')[-1] for p in v])
