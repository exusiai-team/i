"""12 月每天补的短块逐段打开看：每一段、每种规格里真有哪几天的数据，哪些交易日只有「无数据」空标记。只读。"""
import json
import re
from collections import defaultdict
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

rows = C.listing('partial/')
con = sqlx.connect()
seg = defaultdict(lambda: [0, 0, set(), '', ''])
want = []
for p, s, h, u in rows:
    m = re.match(r'partial/2026-12/([^/]+)/(\d{4}-\d{4})/([^/]+)/underlying=([^/]+)/', p)
    if not m:
        print('其它', p, s)
        continue
    k = (m[1], m[2], 'nodata' if p.endswith('.nodata') else p.rsplit('.', 1)[1])
    x = seg[k]
    x[0] += 1
    x[1] += s
    x[2].add(m[4])
    x[3] = min(x[3] or u, u)
    x[4] = max(x[4], u)
    if p.endswith('.parquet') and (s < 40e6):
        want.append(p)
for k, x in sorted(seg.items()):
    print(*k, x[0], len(x[2]), f'{x[1] / 1e6:.1f}MB', x[3], x[4], sep='\t')
got = C.fetch(['_meta/partial/dec.json'], Path('dl'))
print(Path(got['_meta/partial/dec.json'][0]).read_text()[:3000])
print('打开', len(want), '个', sum(s for p, s, _, _ in rows if p in set(want)) / 1e9, 'GB')
con.execute('create table d (spec varchar, seg varchar, sym varchar, date int, n bigint)')
for i in range(0, len(want), 1500):
    g = C.fetch(want[i:i + 1500], Path('dl'))
    con.execute(f"""insert into d select regexp_extract(filename, '2026-12/([^/]+)/', 1), regexp_extract(filename, '/(\\d{{4}}-\\d{{4}})/', 1), regexp_extract(filename, 'underlying=([^/]+)/', 1), date::int, count(*) from
        read_parquet({lst([v[0] for v in g.values()])}, filename = true, union_by_name = true, hive_partitioning = false) group by all""")
show(con, '每段每天', "select spec, seg, date, count(distinct sym) syms, sum(n) nrows from d group by all order by 1, 2, 3", 600)
show(con, '每天', "select date, count(distinct spec) specs, count(distinct sym) syms, sum(n) nrows from d group by all order by 1", 60)
