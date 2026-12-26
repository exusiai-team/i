"""给剔除名单用：补回的每个文件的完整位置和里面有哪些天；2018-09-04 持仓量每个标的的合约数和前后几天比。只打印位置和计数。"""
from collections import defaultdict
from pathlib import Path

import common as C
import sqlx
from report_util import db

con = sqlx.connect()
ls = [r for p in ('rebuilt/', 'refetched/', 'remapped/') for r in C.listing(p) if r[0].endswith('.parquet') and '_quarantine' not in r[0]]
for r in ls:
    C.KNOWN[r[0]] = (r[1], r[2])
ps = sorted(r[0] for r in ls if 'closequote' not in r[0] and 'tradeagg' not in r[0])
print('文件', len(ls), '要看日期', len(ps), f'{sum(r[1] for r in ls if r[0] in set(ps)) / 1e6:.0f} MB')
for i in range(0, len(ps), 200):
    C.fetch(ps[i:i + 200], Path('dl'))
D = defaultdict(list)
for i in range(0, len(ps), 300):
    fs = [p for p in ps[i:i + 300] if Path('dl', p).exists()]
    for f, d, n in con.execute('select filename, date::int, count(*) from read_parquet([' + ','.join(f"'dl/{p}'" for p in fs) + '], union_by_name = true, hive_partitioning = false, filename = true) group by 1, 2').fetchall():
        D[f[3:]].append(d)
for p in ps:
    print('PF', p, ','.join(map(str, sorted(D.get(p, [])))), sep='\t')
for r in sorted(ls):
    print('PZ', r[0], r[1], r[2][:12], sep='\t')
    if 'closequote' in r[0] or 'tradeagg' in r[0]:
        print('PQ', r[0], sep='\t')
b = db()
for r in b.execute("""with o as (select sym, date, max(n) n from bday_oi where src in ('extra', 'partial') group by 1, 2), t as (select sym, median(n) m, count(*) c from o where date in (20180829, 20180830, 20180831, 20180905, 20180906, 20180907) group by 1)
    select t.sym, coalesce(o.n, 0), t.m::int from t left join o on o.sym = t.sym and o.date = 20180904 where t.c >= 4 and coalesce(o.n, 0) < 0.97 * t.m order by 1""").fetchall():
    print('OP', *r, sep='\t')
