"""成交漏记的单日：那一组标的当天最后成交时刻是不是提前停了、收盘报价和标的价是不是对不上。只打印计数与时刻。"""
from report_util import db, show

con = db()
con.execute("create table e as select sym, date, max(vol) vol, max(nvol) nvol, max(lt_max) lt from bday_eod where src in ('extra', 'partial') group by 1, 2")
con.execute("create table ti as select date, row_number() over (order by date)::int i from (select date from e group by 1 having count(*) > 200)")
con.execute("create table x as select e.*, i, substr(sym, 1, 1) c, median(lt) over w m, median(nvol) over w mn from e join ti using (date) window w as (partition by sym order by i rows between 10 preceding and 10 following)")
show(con, '活跃标的（平时每天 ≥ 100 个合约有成交）按首字母同时提前停止成交的日子', """select date, c, count(*) n, count(*) filter (lt < m - 1200000) early, median(lt) filter (lt < m - 1200000) / 3600000.0 lt, string_agg(sym, ' ' order by sym) filter (lt < m - 1200000) eg from x where mn >= 100 and lt > 0
    and date not in (20161125,20170703,20171124,20180703,20181123,20181224,20190703,20191129,20191224,20201127,20201224,20211126,20221125,20230703,20231124,20240703,20241129,20241224,20250703,20251128,20251224,20261127) group by 1, 2 having early >= 3 order by 1, 2""", 80)
for d, cs in ((20220504, 'QR'), (20210329, 'PQRSTU'), (20220921, 'M'), (20210921, 'E'), (20231027, 'R'), (20250407, 'DEFGHIJKL'), (20190520, 'ABC'), (20231214, 'BC')):
    show(con, f'{d} {cs} 与其它字母的最后成交时刻', f"select contains('{cs}', c) grp, count(*) n, median(lt) / 3600000.0 lt, quantile_cont(lt, 0.1) / 3600000.0 lt10, median(m) / 3600000.0 usual, median(nvol / mn) nvol_ratio from x where date = {d} and mn >= 50 group by 1 order by 1")
show(con, '卖价低于内在价值：按日子与标的', "select date, count(distinct sym) syms, sum(n)::bigint n, string_agg(sym || ':' || n, ' ' order by n desc)[1:260] eg from vday where chk = 'ask_lt_intr' and sym not in ('VIX', 'VIXW', 'JNUG1', 'DJX', 'CRUS') group by 1 having count(distinct sym) >= 5 order by 3 desc", 30)
