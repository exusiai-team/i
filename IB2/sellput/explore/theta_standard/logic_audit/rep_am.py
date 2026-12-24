"""整天没有的标的·日完整清单：登记过的（按数据集、日期列标的）；没登记、EOD 有而持仓量没有的。行首是清单名，供导出。"""
from pathlib import Path

from report_util import db, show

con = db()
fs = [str(p) for p in Path('prev').rglob('c_remaining.parquet')]
con.execute(f"create table rr as select distinct split_part(rel, '/', 1) ds, regexp_extract(rel, 'underlying=([^/]+)/', 1) sym, date from read_parquet({fs})")
con.execute("create table e as select distinct sym, date from bday_eod where src in ('extra', 'partial') and n > 0")
con.execute("create table o as select distinct sym, date from bday_oi where src in ('extra', 'partial') and n > 0")
show(con, '登记的整天缺口：每类', "select ds, count(*) n, count(distinct sym) syms, count(distinct date) d from rr group by 1 order by 1")
for tag, sql in (('REM', "select ds, date, count(*) n, string_agg(sym, ' ' order by sym) from rr group by 1, 2 order by 1, 2"),
                 ('OI1', "select e.sym, e.date, (r.sym is not null)::int reg from e left join o using (sym, date) left join (select * from rr where ds = 'option_oi') r on r.sym = e.sym and r.date = e.date where o.sym is null and e.date <> 20190202 order by 2, 1")):
    print('#' + tag)
    for r in con.execute(sql).fetchall():
        print(tag + '\t' + '\t'.join(str(x) for x in r))
