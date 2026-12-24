"""EOD 与持仓量：整天、整月只有一边有的标的与日期。只打印计数与位置。"""
from report_util import db, show

con = db()
con.execute("create table e as select sym, date, max(n) n, max(vol) vol from bday_eod where src in ('extra', 'partial') and n > 0 group by 1, 2")
con.execute("create table o as select sym, date, max(n) n from bday_oi where src in ('extra', 'partial') and n > 0 group by 1, 2")
con.execute("create table td as select date from e group by 1 having count(*) > 200")
con.execute("create table ti as select date, row_number() over (order by date)::int i from td")
con.execute("create table j as select coalesce(e.sym, o.sym) sym, coalesce(e.date, o.date) date, e.n en, o.n od, e.vol from e full join o using (sym, date) join td on td.date = coalesce(e.date, o.date)")
show(con, '总数', "select count(*) n, count(*) filter (en is null) only_oi, count(*) filter (od is null) only_eod, count(distinct sym) filter (en is null) s1, count(distinct sym) filter (od is null) s2 from j")
show(con, '按年', "select date // 10000 y, count(*) filter (en is null) only_oi, count(distinct sym) filter (en is null) s1, count(*) filter (od is null) only_eod, count(distinct sym) filter (od is null) s2 from j group by 1 order by 1")
for c, t in (('en is null', '只有持仓量、没有 EOD'), ('od is null', '只有 EOD、没有持仓量')):
    show(con, t + '：按日子', f"select date, count(*) n, string_agg(sym, ' ' order by sym)[1:120] eg from j where {c} group by 1 order by 2 desc, 1", 25)
    show(con, t + '：连续 3 天以上的段', f"with x as (select sym, date, i, i - row_number() over (partition by sym order by i) g, coalesce(en, od) n from j join ti using (date) where {c}) select sym, min(date) a, max(date) b, count(*) d, median(n)::int n from x group by sym, g having count(*) >= 3 order by 4 desc, 1", 110)
