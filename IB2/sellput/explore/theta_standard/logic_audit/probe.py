"""试探：列一遍 bucket 存清单；每类数据抽几个文件看列、类型、行组，存少量样本行（加密）供写检查时对照。只读。"""
import json
import re
import time
from collections import defaultdict
from pathlib import Path

import duckdb

import common as C

OUT = Path('out')
OUT.mkdir(exist_ok=True)
t0 = time.time()
rows = C.listing()
print(f'列目录 {len(rows)} 个文件，{time.time() - t0:.0f}s', flush=True)
con = duckdb.connect()
with open(OUT / 'listing.tsv', 'w') as f:
    f.write('path\tsize\thash\tuploaded\n')
    for r in rows:
        f.write('\t'.join(map(str, r)) + '\n')
size = {p: s for p, s, _, _ in rows}
top = defaultdict(lambda: [0, 0])
for p, s in size.items():
    k = '/'.join(p.split('/')[:2]) if p.startswith(('extra/', 'rebuilt/', 'remapped/', '_meta/')) else p.split('/')[0]
    top[k][0] += 1
    top[k][1] += s
for k, (n, s) in sorted(top.items(), key=lambda x: -x[1][1]):
    print(f'{k}\t{n}\t{s / 1e9:.3f} GB', flush=True)
want = []
for ds in ('option_eod', 'option_oi', 'option_quote_1m', 'option_greeks1_1m', 'option_trade_quote', 'option_greeks_eod', 'option_quoteb_1s',
           'option_at', 'yf_daily', 'ohlc_1m'):
    for sym in ('SPX', 'SPXW', 'QQQ', 'AAPL', 'VIX', '_VIX', 'NDXP'):
        for y in (2016, 2018, 2020, 2021, 2024, 2026):
            c = sorted(p for p in size if p.startswith(f'extra/{ds}/underlying={sym}/') and p.endswith('.parquet')
                       and (f'/year={y}/' in p or ds == 'yf_daily') and size[p] < 80e6)
            if c:
                want.append(c[len(c) // 2])
want += [p for p in size if p.startswith('extra/ref/')][:60]
for pre in ('rebuilt/', 'remapped/', 'partial/'):
    c = sorted(p for p in size if p.startswith(pre))
    by = defaultdict(list)
    for p in c:
        by[re.sub(r'underlying=.*', '', p)].append(p)
    for k, v in by.items():
        want += v[:3]
want = sorted(set(want))
meta = [p for p in size if p.startswith('_meta/') and p.count('/') <= 2 and size[p] < 30e6 and '/zstd3' not in p
        and '/pool/day_' not in p] + [p for p in size if p.startswith('_meta/repair/')]
print(f'抽 {len(want)} 个数据文件、{len(set(meta))} 个 _meta 文件', flush=True)
root = Path('dl')
t0 = time.time()
got = C.fetch(want + sorted(set(meta)), root)
print(f'下载 {sum(v[1] for v in got.values()) / 1e6:.0f} MB，{time.time() - t0:.0f}s', flush=True)
info = {}
for p in want:
    if p not in got or not p.endswith('.parquet'):
        continue
    q = got[p][0]
    try:
        sch = [(r[0], r[1]) for r in con.execute(f"describe select * from read_parquet('{q}')").fetchall()]
        n = con.execute(f"select count(*) from read_parquet('{q}')").fetchone()[0]
        samp = con.execute(f"select * from (select *, row_number() over () rn from read_parquet('{q}')) where rn%greatest({n}//12,1)=0 limit 12").fetchall()
        info[p] = {'size': size[p], 'rows': n, 'schema': sch, 'sample': [[str(x) for x in r] for r in samp]}
    except Exception as e:  # noqa: BLE001
        info[p] = {'error': str(e)[:300]}
json.dump(info, open(OUT / 'probe.json', 'w'), ensure_ascii=False)
seen = {}
for p, i in info.items():
    ds = p.split('/')[1] if p.startswith('extra/') else p.split('/')[0]
    k = (ds, json.dumps(i.get('schema')))
    if k not in seen:
        seen[k] = p
        print('SCHEMA', ds, p, i.get('rows'), i.get('schema') or i.get('error'), flush=True)
import shutil
shutil.copytree(root / '_meta', OUT / '_meta', dirs_exist_ok=True)
for p in want:
    if not p.endswith('.parquet') and p in got:
        d = OUT / 'side' / p
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(got[p][0], d)
shutil.copytree(root / 'extra' / 'ref', OUT / 'ref', dirs_exist_ok=True) if (root / 'extra' / 'ref').exists() else None
