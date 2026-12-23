"""持仓量增量大面积超过成交量的日子：是不是前一个交易日的 EOD 成交量只有一部分。只打印计数与比例。"""
from report_util import db, show

con = db()
con.execute("create table e as select sym, date, max(vol) vol, max(nvol) nvol, max(n) n, max(lt_max) lt from bday_eod where src in ('extra', 'partial') group by 1, 2")
con.execute("create table td as select date from e group by 1 having count(*) > 200")
con.execute("create table ti as select date, row_number() over (order by date)::int i from td")
con.execute("create table ev as select e.*, i, median(vol) over (partition by sym order by i rows between 10 preceding and 1 preceding) p, median(vol) over (partition by sym order by i rows between 1 following and 10 following) q from e join ti using (date)")
con.execute("create table d as select sym, date, i, ninc, bad_same, bad_same > 0.2 * ninc bad from bday_doi join ti using (date) where ninc >= 10")
show(con, '坏日占比最高的日子，以及这些标的前一日成交量相对平时', """with a as (select d.date, count(*) syms, count(*) filter (bad) nbad, median(ev.vol / nullif((ev.p + ev.q) / 2, 0)) filter (bad) vr_bad, median(ev.vol / nullif((ev.p + ev.q) / 2, 0)) filter (not bad) vr_ok, any_value(ev.date) prev,
    median(ev.lt) filter (bad) / 3600000.0 lt_bad, median(ev.lt) filter (not bad) / 3600000.0 lt_ok, min(d.sym) filter (bad) s0, max(d.sym) filter (bad) s1 from d join ev on ev.sym = d.sym and ev.i = d.i - 1 group by 1) select *, nbad / syms r from a where nbad >= 12 and nbad > 0.05 * syms order by date""", 80)
for x in (20200504, 20231030, 20231208, 20231215, 20231218, 20190521, 20200206):
    show(con, f'{x} 被标记的标的首字母', f"select substr(sym, 1, 1) c, count(*) n, count(*) filter (bad) bad from d where date = {x} group by 1 order by 1", 30)
