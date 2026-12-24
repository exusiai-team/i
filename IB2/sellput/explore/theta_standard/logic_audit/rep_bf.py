"""给剔除名单备料之二：买价高于卖价那几天的标的；补回来的文件里具体是哪些标的·日。只打印位置和计数。"""
import re
from pathlib import Path

import common as C
import sqlx
from report_util import db

con = db()
for d in (20200916, 20201019, 20210624, 20210929, 20220303, 20220517, 20230705, 20231019, 20250407, 20250404, 20250730, 20251022, 20261120):
    r = con.execute(f"select v.sym, max(v.cds) c, max(q.cds) n from vq v join bday_q q using (kind, spec, src, sym, date) where v.date = {d} and v.chk = 'crossed' and v.kind = 'quote_1m' and v.cds >= 0.02 * q.cds and v.cds >= 3 group by 1 order by 1").fetchall()
    print('XS', d, ' '.join(f'{a}:{b}/{c}' for a, b, c in r), sep='\t')
for k in ('quote_1m', 'quoteb_1s', 'tq', 'greeks1_1m'):
    print('SY', k, ' '.join(x[0] for x in con.execute(f"select distinct sym from bday_q where kind = '{k}' union select distinct sym from bday_te where '{k}' = 'tq' order by 1").fetchall()), sep='\t')
c2 = sqlx.connect()
ls = [r for p in ('rebuilt/option_quote_1m/', 'remapped/') for r in C.listing(p) if r[0].endswith('.parquet') and '_quarantine' not in r[0]]
for r in ls:
    C.KNOWN[r[0]] = (r[1], r[2])
ps = [r[0] for r in ls]
for i in range(0, len(ps), 200):
    C.fetch(ps[i:i + 200], Path('dl'))
ps = [p for p in ps if Path('dl', p).exists()]
g = {}
for p in ps:
    a = p.split('/')
    g.setdefault((a[0], a[1]), []).append(p)
for (a, b), fs in sorted(g.items()):
    q = 'read_parquet([' + ','.join(f"'dl/{f}'" for f in fs) + '], union_by_name = true, hive_partitioning = false, filename = true)'
    cols = [x[0] for x in c2.execute(f'describe select * from {q}').fetchall()]
    z = "count(*) filter (ask > 0)" if 'ask' in cols else 'count(*)'
    r = c2.execute(f"select regexp_extract(filename, 'underlying=([^/]+)', 1) s, date::int d, count(distinct (expiration, strike, \"right\")) n, {z} q, string_agg(distinct regexp_extract(filename, '_(dte[0-9N][0-9one]*)', 1), '+') sp from {q} group by 1, 2 order by 1, 2").fetchall()
    s = [f'{x[0]}:{x[1]}:{x[2]}:{int(x[3] > 0)}:{x[4]}' for x in r]
    print('FX', a, b, len(s), sep='\t')
    for i in range(0, len(s), 80):
        print('FL', a, b, ' '.join(s[i:i + 80]), sep='\t')
