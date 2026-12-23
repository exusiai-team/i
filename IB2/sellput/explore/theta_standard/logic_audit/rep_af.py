"""持仓增量超过成交量的占比，按首字母 × 月（每格是千分比），找某一组标的长期漏成交的月份。只打印比例。"""
from report_util import db, show

con = db()
con.execute("create table d as select sym, date // 100 ym, case when sym in ('SPX','SPXW','SPXPM','NDX','NDXP','RUT','RUTW','VIX','VIXW','XSP','OEX','XEO','DJX','XND','MXEA','MXEF') then '指数' else substr(sym, 1, 1) end c, ninc, bad_same from bday_doi where date not in (20161011, 20170627, 20191011, 20200504)")
show(con, '千分比：首字母 × 月', "select ym, string_agg(c || round(1000 * r)::int, ' ' order by c) x from (select ym, c, sum(bad_same) / sum(ninc) r from d where ym >= 201801 group by all having sum(ninc) > 3000) group by 1 order by 1", 120)
con.execute("create table g as select ym, c, sum(bad_same) / sum(ninc) r, sum(ninc) n from d group by all")
show(con, '某字母明显高于同月其他字母（≥ 3 倍且 ≥ 2%）', "with m as (select *, median(r) over (partition by ym) md from g where n > 3000) select ym, c, r, md from m where r >= 0.02 and r > 3 * md order by 1, 2", 80)
show(con, '2023-05 到 2024-01 的 B、C：按标的', "select sym, sum(ninc) n, sum(bad_same) / sum(ninc) r from d where ym between 202305 and 202401 and substr(sym, 1, 1) in ('B', 'C') group by 1 having sum(ninc) > 2000 order by 3 desc limit 50", 50)
