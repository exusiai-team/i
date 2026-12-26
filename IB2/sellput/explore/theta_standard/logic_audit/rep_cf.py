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
P = {f'rebuilt/option_eod/underlying={s}/year={d // 10000}/{s}_eod_{t}_{d // 100}.parquet' for s, d, _ in W for t in ('closequote', 'preclose', 'refix', 'refix2')} | {f'rebuilt/option_eod/underlying={s}/year={d // 10000}/{s}_eod_refix2_{d // 100}_early.parquet' for s, d, _ in W}
P, WW = sorted(P), {(s, d) for s, d, _ in W}
got = {}
for i in range(0, len(P), 100):
    got |= C.fetch_path(P[i:i + 100], Path('dl'))
n, A = defaultdict(dict), {}
keys = defaultdict(set)
for f, v in got.items():
    s, t = f.split('underlying=')[1].split('/')[0], f.split('_eod_')[1].split('_')[0]
    t += '_early' if f.endswith('_early.parquet') else ''
    A[t] = A.get(t, 0) + 1
    cols = [x[0] for x in con.execute(f"describe select * from read_parquet('{v[0]}', hive_partitioning = false)").fetchall()]
    Q = 'quote_time' if 'quote_time' in cols else 'source'
    for d, c, q in con.execute(f"select date::int, count(*) filter (ask > 0), min({Q}) from read_parquet('{v[0]}', hive_partitioning = false) group by 1").fetchall():
        n[(s, d)][t] = (c, str(q))
    if (s, 0) or True:
        for d, *k in con.execute(f"select distinct date::int, expiration, strike, \"right\" from read_parquet('{v[0]}', hive_partitioning = false) where ask > 0").fetchall():
            if (s, d) in WW:
                keys[(s, d)].add(tuple(k))
h = Counter()
for s, d, z in W:
    a = {k: str(v.get('status'))[:30] for k, v in by.get((s, str(d // 100)), {}).items()}
    x = str(pre.get(f'{s}|{d // 100}', {}).get('status'))[:14]
    y = str(rf.get(f'{s}|{d // 100}', {}).get('status'))[:14]
    print('LF', s, d, z, a, x, y, n.get((s, d)), len(keys.get((s, d), ())), sep='\t')
    h[(s if s in ('OEX', 'MXEA', 'MXEF', 'XND', 'XSP', 'SPX', 'SPXW', 'VIX', 'VIXW') else '其他', '|'.join(sorted(set(v[:8] for v in a.values()))), x, y)] += 1
for k, c in h.most_common():
    print('SUM', *k, c, sep='\t')
print('文件', A)
r2 = p.get('refix2', {})
print('整批做完', p.get('done'), '漏补二', len(r2), Counter(str(v.get('status', ''))[:22] for v in r2.values()).most_common(12))
for k, v in sorted(r2.items()):
    print('R2', k, v.get('days'), v.get('hole_rows'), v.get('filled_rows'), v.get('quote_time'), v.get('validated'), str(v.get('status'))[:70], json.dumps(v.get('check'), ensure_ascii=False)[:120], sep='\t')
print('漏补一', Counter(str(v.get('status', ''))[:22] for v in rf.values()).most_common(12))
gk = {k: str(v)[:600] for k, v in p.items() if 'greek' in k.lower() or 'gk' in k.lower()}
print('GK', gk)
import subprocess, sys
sys.stdout.flush()
subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('rep_by.py')), 'b7_files.csv'], check=True)
