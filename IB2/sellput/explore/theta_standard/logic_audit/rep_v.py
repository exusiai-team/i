"""按首字母分组找「前一日成交量少了一部分」：持仓增量超过成交量的合约占比，在同一组标的里同时升高的日子。只打印计数与比例。"""
from report_util import db, show

con = db()
con.execute("create table e as select sym, date, max(vol) vol, max(lt_max) lt from bday_eod where src in ('extra', 'partial') group by 1, 2")
con.execute("create table ti as select date, row_number() over (order by date)::int i from (select date from e group by 1 having count(*) > 200)")
con.execute("create table d as select sym, substr(sym, 1, 1) c, date, i, ninc, bad_same, bad_same / ninc r from bday_doi join ti using (date) where ninc >= 15")
con.execute("create table g as select date, i, c, count(*) n, sum(bad_same) / sum(ninc) r, median(r) m, count(*) filter (r > 0.05) nb from d group by all")
con.execute("create table h as select *, median(r) over (partition by c order by i rows between 20 preceding and 20 following) br, median(m) over (partition by c order by i rows between 20 preceding and 20 following) bm from g")
show(con, '各年：全市场占比的平时水平', "select date // 10000 y, median(r) r, quantile_cont(r, 0.9) r90, median(m) m, quantile_cont(m, 0.9) m90 from h where n >= 5 group by 1 order by 1")
con.execute("create table k as select * from h where n >= 5 and r > br + 0.04 and m > bm + 0.03 and nb >= 0.4 * n")
show(con, '升高的日子（日期是持仓日，对应前一交易日的成交）', """select k.date, p.date prev, count(*) letters, sum(n) syms, sum(nb) nb, sum(r * n) / sum(n) r, sum(br * n) / sum(n) base, string_agg(c || ':' || nb || '/' || n || '=' || round(r, 2), ' ' order by c)[1:170] eg
    from k join ti p on p.i = k.i - 1 group by 1, 2 order by 1""", 150)
show(con, '首尾：前一日最后成交时刻明显早于平时的标的·日，按天（不含半日市）', """with x as (select sym, date, i, lt, median(lt) over (partition by sym order by i rows between 10 preceding and 10 following) m, median(vol) over (partition by sym order by i rows between 10 preceding and 10 following) mv from e join ti using (date)), y as (select * from x where mv >= 3000 and lt < m - 900000 and lt > 0)
    select date, count(*) n, median(lt) / 3600000.0 lt, string_agg(sym || ':' || round(lt / 3600000.0, 2), ' ' order by sym)[1:150] eg from y group by 1 having count(*) >= 3 order by 1""", 80)
