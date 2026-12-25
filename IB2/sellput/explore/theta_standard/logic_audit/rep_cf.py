"""收盘买卖价还没补齐的日子：补数那边这个标的·月记的是什么状态、已补的文件里这天各有多少合约、下一步能不能再请求。只打印计数。"""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

import common as C

con = duckdb.connect()
W = [(s, int(d), int(z)) for s, d, z in csv.reader(open(Path(__file__).with_name('a1_left.csv')))]
g = C.fetch_path(['_meta/repair/phase_o_progress.json', '_meta/repair/phase_p_progress.json'], Path('dl'))
o, p = (json.load(open(g[k][0])) for k in ('_meta/repair/phase_o_progress.json', '_meta/repair/phase_p_progress.json'))
pd, pre, rf = o.get('pool_done', {}), p.get('preclose', {}), p.get('refix', {})
by = defaultdict(dict)
for k, v in pd.items():
    s, ym, *per = k.split('|')
    by[(s, ym)][per[0] if per else ''] = v
print('pool_done', len(pd), Counter(str(v.get('status'))[:20] for v in pd.values()).most_common(10), next(iter(pd.items())))
P = {f'rebuilt/option_eod/underlying={s}/year={d // 10000}/{s}_eod_{t}_{d // 100}.parquet' for s, d, _ in W for t in ('closequote', 'preclose', 'refix')}
P = sorted(P)
got = {}
for i in range(0, len(P), 100):
    got |= C.fetch_path(P[i:i + 100], Path('dl'))
n = defaultdict(dict)
for f, v in got.items():
    s, t = f.split('underlying=')[1].split('/')[0], f.split('_eod_')[1].split('_')[0]
    for d, c, q in con.execute(f"select date::int, count(*) filter (ask > 0), min(quote_time) from read_parquet('{v[0]}', hive_partitioning = false) group by 1").fetchall():
        n[(s, d)][t] = (c, str(q))
h = Counter()
for s, d, z in W:
    a = {k: str(v.get('status'))[:30] for k, v in by.get((s, str(d // 100)), {}).items()}
    x = str(pre.get(f'{s}|{d // 100}', {}).get('status'))[:14]
    y = str(rf.get(f'{s}|{d // 100}', {}).get('status'))[:14]
    print('LF', s, d, z, a, x, y, n.get((s, d)), sep='\t')
    h[(s if s in ('OEX', 'MXEA', 'MXEF', 'XND', 'XSP', 'SPX', 'SPXW', 'VIX', 'VIXW') else '其他', '|'.join(sorted(set(v[:8] for v in a.values()))), x, y)] += 1
for k, c in h.most_common():
    print('SUM', *k, c, sep='\t')
