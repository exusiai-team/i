"""标的价单日取错：用平价推出来的标的价对照，把差距小于 15% 的也找出来。只打印标的、日期和比值。"""
from report_util import db, show

con = db()
con.execute("create table u as select sym, date, max(und) und, any_value(s_par) sp, any_value(par_hs) hs from bday_x where und > 0 and s_par > 0 and sym not in ('VIX', 'VIXW', 'DJX') group by 1, 2")
con.execute("create table w as select *, sp / und r, median(sp / und) over v rm, lag(und) over o up, lead(und) over o uq, lag(sp) over o pp, lead(sp) over o pq from u window v as (partition by sym order by date rows between 10 preceding and 10 following), o as (partition by sym order by date)")
con.execute("create table bad as select *, und / sqrt(up * uq) - 1 du, sp / sqrt(pp * pq) - 1 dp from w where abs(r / rm - 1) > greatest(0.02, 4 * hs / und) and up > 0 and uq > 0 and pp > 0 and pq > 0")
show(con, '总数', "select count(*) n, count(distinct sym) syms, count(*) filter (abs(du) > 3 * abs(dp) and abs(du) > 0.02) und_wrong, count(*) filter (abs(dp) > 3 * abs(du) and abs(dp) > 0.02) par_wrong from bad")
show(con, '标的价单日取错（标的价偏离前后两天，平价推出来的没偏离）按日子', "select date, count(*) n, string_agg(sym || ':' || round(1 / (r / rm), 3), ' ' order by abs(r / rm - 1) desc)[1:300] eg from bad where abs(du) > 3 * abs(dp) and abs(du) > 0.02 group by 1 order by 2 desc, 1", 100)
show(con, '平价推出来的单日偏离、标的价没偏离，按日子（= 收盘报价有问题）', "select date, count(*) n, string_agg(sym || ':' || round(r / rm, 3), ' ' order by abs(r / rm - 1) desc)[1:200] eg from bad where abs(dp) > 3 * abs(du) and abs(dp) > 0.02 group by 1 having count(*) >= 3 order by 2 desc", 50)
show(con, '按年', "select date // 10000 y, count(*) filter (abs(du) > 3 * abs(dp) and abs(du) > 0.02) und_wrong, count(*) filter (abs(dp) > 3 * abs(du) and abs(dp) > 0.02) par_wrong from bad group by 1 order by 1")
