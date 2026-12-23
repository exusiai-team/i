"""逐笔成交文件的大小清单（按标的），给断档扫描分组用。只列目录。"""
from collections import defaultdict

import common as C

t, n, sp = defaultdict(int), defaultdict(int), defaultdict(int)
for p, size, *_ in C.listing('extra/option_trade_quote/'):
    q = C.parse(p)
    if q and q['ext'] == 'parquet':
        t[q['sym']] += size
        n[q['sym']] += 1
        sp[(q['spec'], q['a'] // 100)] += 1
print('SIZE', ' '.join(f'{s}:{n[s]}:{t[s] / 1e9:.1f}' for s in sorted(t)), flush=True)
print('SPEC', dict(sp))
