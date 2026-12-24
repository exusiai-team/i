"""对账：开扫时列出的每个文件，到底有没有被打开过。只打印分类计数与没读到的文件名。"""
from pathlib import Path

import duckdb

import common as C
from report_util import db, show

con = db()
ls = sorted(Path('prev').rglob('listing.tsv'))
print([str(p) for p in ls])
con.execute(f"create table l as select * from read_csv({[str(p) for p in ls]}, delim='\t', header=true, all_varchar=true, filename=true, quote='')")
show(con, '每次运行列出的文件', "select filename, count(*) n, sum(size::bigint) / 1e12 tb, max(uploaded) from l group by 1 order by 1")
rows = con.execute("select path, max(size::bigint), count(distinct hash), min(filename), count(distinct filename) from l group by 1").fetchall()
rd = {p for (p,) in con.execute("select distinct path from files").fetchall()}
nr = dict(con.execute("select path, max(rows) from files group by 1").fetchall())
print('读过的不同文件', len(rd), '其中清单外', len(rd - {r[0] for r in rows}))
t = []
for p, s, nh, _, nf in rows:
    q = C.parse(p)
    cls = (q['root'].split('/')[0], q['ds'], q['ext']) if q else ('/'.join(p.split('/')[:2]) if '/' in p else p, '', '.' + p.rsplit('.', 1)[-1])
    t.append((p, *cls, s, nh, nf, p in rd))
import pandas as pd
df = pd.DataFrame(t, columns=['path', 'root', 'ds', 'ext', 'size', 'nh', 'nf', 'rd'])
con.execute('create table c as select * from df')
show(con, '按类：列出、读过、没读过', "select root, ds, ext, count(*) n, sum(size) / 1e9 gb, count(*) filter (rd) rd, count(*) filter (not rd) unread, sum(size) filter (not rd) / 1e9 ungb, count(*) filter (not rd and size > 0) un_nonzero from c group by all order by 1, 2, 3", 120)
show(con, '期权 parquet 没读过的', "select root, ds, count(*) n, min(path), max(path), sum(size) / 1e9 gb from c where not rd and ds like 'option%' and ext = 'parquet' group by all order by 3 desc", 60)
show(con, '两次列清单之间内容变过的文件（先后不同哈希）', "select root, ds, ext, count(*) n, min(path) from c where nh > 1 group by all order by 4 desc", 40)
show(con, '只在一部分清单里出现的文件（扫描期间新增或删除）', "select root, ds, ext, nf, count(*) n, min(path) from c where nf < (select max(nf) from c) group by all order by 5 desc", 40)
