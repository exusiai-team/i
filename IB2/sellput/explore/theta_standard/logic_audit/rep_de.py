"""持仓量漏行：前一天、后一天都有同一个合约，中间这天没有。2026-10-15 起逐日数，列出标的和日期，给重新请求用。只读，只打印计数、日期与标的。

用法：rep_de.py <起始日 YYYYMMDD>
"""
import re
import sys
from pathlib import Path

import common as C
from report_util import db, show
from sqlx import lst

A = int(sys.argv[1])
con = db()
con.execute("set preserve_insertion_order=false; set temp_directory='ddtmp'")
old = [ln.split('\t')[0] for ln in open(next(Path('prev').rglob('listing.tsv')))]
ps = []
for p in old:
    if p.startswith('extra/') and '/option_oi/' in f'/{p}' or p.startswith('extra/option_oi/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet':
            q['path'] = p
            ps.append(q)
C.mark_covered(ps)
ps = [q for q in ps if not q['cover'] and q['b'] >= A // 100]
best = {}
for q in ps:
    k = q['sym']
    r = C.rank(q)
    if k not in best or r > best[k][0]:
        best[k] = (r, [q['path']])
    elif r == best[k][0]:
        best[k][1].append(q['path'])
want = [p for _, v in best.values() for p in v]
print('10、11 月的持仓量文件', len(want), '个，标的', len(best))
dec = [r[0] for r in C.listing('partial/2026-12/') if '/option_oi/' in r[0] and '/pool2' not in r[0] and r[0].endswith('.parquet')]
print('12 月短块', len(dec))
con.execute('create table o (sym varchar, date int, exp int, strike double, cp varchar, oi bigint)')
allp = want + dec
got = 0
for i in range(0, len(allp), 400):
    g = C.fetch_path(allp[i:i + 400], Path('dl'))
    got += len(g)
    con.execute(f"""insert into o select distinct regexp_extract(filename, 'underlying=([^/]+)/', 1), date::int, expiration::int, strike, "right", open_interest from read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false, filename = true) where date >= {A}""")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
print('下到', got, '个')
con.execute("create table x as select date, row_number() over (order by date)::int di from (select date from o group by 1 having count(distinct sym) > 200)")
con.execute("create table h as with k as (select sym, exp, strike, cp, oi, di, lead(di) over w nx, lead(oi) over w noi from (select sym, exp, strike, cp, any_value(oi) oi, di from o join x using (date) group by all) window w as (partition by sym, exp, strike, cp order by di)) select sym, exp, strike, cp, oi, noi, nx - di - 1 gap, unnest(generate_series(di + 1, nx - 1)) di from k where nx > di + 1")
con.execute('create table y as select h.*, x.date from h join x using (di)')
con.execute('create table n as select sym, date, count(*) n from o group by all')
show(con, '每天漏行', "select y.date, count(*) n, count(distinct y.sym) syms, count(*) filter (oi > 0) was_pos, sum(oi)::bigint oi_prev, sum(noi)::bigint oi_next, count(*) filter (gap = 1) one_day, max(gap) mg, any_value(t.n)::bigint total, any_value(t.s) tsyms from y join (select date, sum(n) n, count(*) s from n group by 1) t using (date) group by 1 order by 1", 80)
show(con, '漏掉的合约前一天持仓多少', "select date // 100 ym, case when oi = 0 then '0' when oi <= 10 then '1-10' when oi <= 100 then '11-100' when oi <= 1000 then '101-1000' else '1000+' end b, count(*) n, sum(noi)::bigint noi from y group by all order by 1, 2")
show(con, '漏掉的比例：漏行合约里前一天是 0、后一天大于 0 的', "select date, count(*) filter (oi = 0 and noi > 0) z2p, count(*) filter (oi = 0 and noi = 0) z2z, count(*) filter (oi > 0) p from y group by 1 order by 1", 80)
show(con, '各标的一共漏多少（最多的 40 只）', "select sym, count(*) n, count(distinct date) days from y group by 1 order by 2 desc", 40)
show(con, '整只当天缺一成以上合约', "select y.date, y.sym, count(*) miss, any_value(n.n) have from y left join n using (sym, date) group by all having count(*) >= 10 and count(*) > 0.1 * (count(*) + coalesce(any_value(n.n), 0)) order by 1, 3 desc", 120)
print('\n### 清单')
for d, s in con.execute("select date, string_agg(sym || ':' || k, ' ' order by k desc, sym) from (select date, sym, count(*) k from y group by all) group by 1 order by 1").fetchall():
    w = s.split(' ')
    for i in range(0, len(w), 60):
        print('L', d, ' '.join(w[i:i + 60]))
