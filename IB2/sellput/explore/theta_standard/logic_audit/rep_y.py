"""Greeks EOD 整天缺的分布（按月、按来源、有没有登记）；2020-05-01 少掉的合约。只打印计数。"""
from report_util import db, show

con = db()
con.execute("create table e as select distinct sym, date, src from bday_eod where src in ('extra', 'partial')")
con.execute("create table g as select distinct sym, date from bday_gk where src in ('extra', 'partial')")
con.execute("create table m as select e.* from e left join g using (sym, date) where g.sym is null")
show(con, 'Greeks 缺、EOD 有：2026 年按月按来源', "select date // 100 ym, src, count(*) n, count(distinct sym) syms, count(distinct date) d, min(date) a, max(date) b from m where date > 20260000 group by all order by 1, 2", 40)
show(con, 'Greeks 缺、EOD 有：2016 年按月', "select date // 100 ym, count(*) n, count(distinct sym) syms from m where date < 20170000 group by all order by 1", 20)
show(con, '12 月：各来源标的数', "select date, count(distinct sym) filter (src = 'partial') e, (select count(distinct sym) from g where g.date = e.date) g from e where date > 20261200 group by 1 order by 1", 30)
show(con, 'Greeks 缺：除 2016 年和 2026-12 外，缺得最多的日子', "select date, count(*) n, string_agg(sym, ',')[1:120] eg from m where date between 20170000 and 20261130 group by 1 having count(*) >= 12 order by 2 desc", 40)
show(con, 'Greeks 缺：除 2016 年和 2026-12 外，按标的', "select sym, count(*) n, min(date) a, max(date) b from m where date between 20170000 and 20261130 group by 1 order by 2 desc", 70)
