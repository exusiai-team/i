"""收盘前时点那一步取原文件时，挑中的文件是不是真的含有那个月（同一年里月文件和年文件并存时会挑错）。只打印计数和位置。"""
import json
from collections import Counter, defaultdict
from pathlib import Path

import common as C

g = C.fetch_path(['_meta/repair/phase_p_progress.json'], Path('dl'))
pre = json.load(open(next(iter(g.values()))[0]))['preclose']
fs = defaultdict(list)
for s in sorted({v['sym'] for v in pre.values()}):
    for r in C.listing(f'extra/option_eod/underlying={s}/'):
        q = C.parse(r[0])
        if q and q['ext'] == 'parquet':
            dte = int(''.join(ch for ch in r[0].split('dte')[-1].split('_')[0] if ch.isdigit()) or 0) if 'dte' in r[0] else 0
            fs[s].append((dte, r[0], q['a'], q['b']))


def pick(s, y):
    c = [x for x in fs[s] if f'year={y}/' in x[1]]
    return max(c) if c else None


h = Counter()
for k, v in sorted(pre.items()):
    s, ym = v['sym'], v['month']
    f = pick(s, ym // 100)
    ok = bool(f and f[2] <= ym <= f[3])
    ck = v.get('check') or {}
    cd = ck.get('day')
    f2 = pick(s, cd // 10000) if cd else None
    ok2 = None if not cd else bool(f2 and f2[2] <= cd // 100 <= f2[3])
    st = '补上' if '已补' in v['status'] else '没报价' if '都没有报价' in v['status'] else '对不上' if '对不上' in v['status'] else v['status'][:20]
    h[(st, '挑的文件含这个月' if ok else '挑错文件', '对照日文件含那个月' if ok2 else '没对照' if ok2 is None else '对照日挑错文件')] += 1
    print('PF', s, ym, v.get('days'), st, ok, ok2, f and f[1].rsplit('/', 1)[1], json.dumps(v.get('probe')), json.dumps(ck, ensure_ascii=False)[:200], sep='\t')
for k, n in h.most_common():
    print('SUM', *k, n, sep='\t')
