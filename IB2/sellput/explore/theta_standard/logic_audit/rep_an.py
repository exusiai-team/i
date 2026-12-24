"""大面积缺数那几天：前后都有、当天没有的标的，登记了没有。只打印计数与标的。"""
from pathlib import Path

from report_util import db, show

con = db()
fs = [str(p) for p in Path('prev').rglob('c_remaining.parquet')]
con.execute(f"create table rr as select distinct split_part(rel, '/', 1) ds, regexp_extract(rel, 'underlying=([^/]+)/', 1) sym, date from read_parquet({fs})")
D = '(20190206, 20190826, 20190827, 20190828, 20190829, 20190830, 20191024, 20191025)'
for ds, t in (('option_eod', 'bday_eod'), ('option_oi', 'bday_oi'), ('option_greeks_eod', 'bday_gk')):
    con.execute(f"create or replace table e as select distinct sym, date from {t} where src in ('extra', 'partial') and n > 0 and date between 20190101 and 20191231")
    con.execute("create or replace table ti as select date, row_number() over (order by date)::int i from (select date from e group by 1 having count(*) > 200 or date in " + D + ")")
    con.execute("create or replace table g as select sym, date, i, lead(i) over (partition by sym order by i) nx from e join ti using (date)")
    con.execute("create or replace table m as select g.sym, ti.date from g join ti on ti.i > g.i and ti.i < g.nx where nx - g.i between 2 and 6")
    show(con, ds + ' 当天没有、前后几天都有', f"select m.date, count(*) n, count(r.sym) reg, count(*) - count(r.sym) unreg, string_agg(m.sym, ' ' order by m.sym) filter (r.sym is null) eg from m left join (select * from rr where ds = '{ds}') r on r.sym = m.sym and r.date = m.date where m.date in {D} group by 1 order by 1")
    show(con, ds + ' 2019 年其它日子没登记的', f"select m.date, count(*) n, string_agg(m.sym, ' ' order by m.sym) eg from m left join (select * from rr where ds = '{ds}') r on r.sym = m.sym and r.date = m.date where m.date not in {D} and r.sym is null group by 1 having count(*) >= 3 order by 2 desc", 20)
