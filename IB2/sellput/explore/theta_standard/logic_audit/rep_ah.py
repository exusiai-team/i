"""盘中数据按规格逐个数缺的日子（同标的同规格首末日之间），并看当天 EOD、逐笔、别的规格有没有；同一规格合约数骤减。只打印计数。用 a 和 b 两次的结果。"""
from report_util import db, show

con = db()
con.execute("create table e as select sym, date, max(n) n, max(vol) vol from bday_eod where src in ('extra', 'partial') group by 1, 2")
con.execute("create table q as select kind, spec, sym, date, max(cds) cds from bday_q where src = 'extra' group by all")
con.execute("create table td as select date from e group by 1 having count(*) > 300")
con.execute("create table s as select kind, spec, sym, date // 10000 y, min(date) a, max(date) b from q group by all")
con.execute("create table r as select kind, spec, sym, min(date) a, max(date) b from q group by all")
con.execute("""create table m as select r.kind, r.spec, r.sym, td.date, e.n en, e.vol ev, (select count(*) from q o where o.kind = r.kind and o.sym = r.sym and o.date = td.date) other
    from r join td on td.date between r.a and r.b join s on s.kind = r.kind and s.spec = r.spec and s.sym = r.sym and s.y = td.date // 10000 left join q on q.kind = r.kind and q.spec = r.spec and q.sym = r.sym and q.date = td.date left join e on e.sym = r.sym and e.date = td.date where q.sym is null""")
show(con, '缺的标的·日（该年有这个规格的文件）：按类与规格', "select kind, spec, count(*) n, count(distinct sym) syms, count(distinct date) d, count(*) filter (en is not null) eod_has, count(*) filter (ev > 0) eod_vol, count(*) filter (other > 0) other_spec from m group by all order by 1, 2", 40)
show(con, '其中 EOD 有这一天的：按日子', "select kind, spec, date, count(*) n, sum(ev)::bigint ev, count(*) filter (other > 0) other_spec, string_agg(sym, ',' order by sym)[1:150] eg from m where en is not null and date <> 20190202 and spec not like '%_dte10' and (kind <> 'tq' or ev > 0) group by all order by n desc, 1, 3", 60)
show(con, '其中 EOD 有、别的规格也没有：按标的·年', "select kind, spec, sym, date // 10000 y, count(*) n, min(date) a, max(date) b from m where en is not null and other = 0 and date <> 20190202 and (kind <> 'tq' or ev > 0) group by all order by n desc", 40)
show(con, '同一规格合约数骤减（不到前后几天一半，平时 ≥ 60）', """with a as (select *, median(cds) over (partition by kind, spec, sym order by date rows between 5 preceding and 1 preceding) p, median(cds) over (partition by kind, spec, sym order by date rows between 1 following and 5 following) f from q where kind <> 'tq'),
    b as (select a.*, e.n en, median(e.n) over (partition by a.kind, a.spec, a.sym order by a.date rows between 5 preceding and 1 preceding) ep from a left join e using (sym, date)) select kind, spec, date, count(*) n, count(*) filter (en < 0.6 * ep) eod_also, string_agg(sym || ':' || cds || '/' || p::int, ',')[1:150] eg from b where p >= 60 and f >= 60 and cds < 0.5 * least(p, f) group by all order by n desc, date""", 60)
