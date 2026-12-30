"""持仓量零星漏行在历年有没有：老合约当天有成交、却没有持仓量行，按月、按天数。只读，只打印计数。"""
from report_util import db, show

con = db()
con.execute("create table z as select date, count(distinct sym) syms, sum(only_e_o_vol)::bigint n, sum(both_eo)::bigint eo, count(*) filter (only_e_o_vol > 0) hit from bday_x where date < 20261201 group by 1")
show(con, '按月', "select date // 100 ym, count(*) nd, sum(n)::bigint n, max(n) mx, arg_max(date, n) dmx, count(*) filter (n > 50) d50, median(n) med, max(hit) symsmax, 1e4 * sum(n) / sum(eo) bp from z group by 1 order by 1", 140)
show(con, '最多的 60 天', "select * from z order by n desc", 60)
