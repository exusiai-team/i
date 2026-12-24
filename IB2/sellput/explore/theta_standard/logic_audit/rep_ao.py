"""盘中几处细节：1 秒与 1 分钟差一分钟的月份、分钟 Greeks 开盘那一行、短于 5 分钟的断档、逐笔窗口外的成交。只打印计数与位置。"""
from report_util import db, show

con = db()
show(con, '1 秒与 1 分钟不同（合约·日过半）的标的·月', "select sym, date // 100 ym, count(*) d, sum(nboth) nb, sum(nboth - eq) ne, sum(mins_diff) md, max(maxdiff) mx, min(date), max(date) from bday_b1 where nboth - eq > 0.3 * nboth and nboth > 20 group by all order by 1, 2", 80)
show(con, '分钟 Greeks：标的价为 0 的行', "select sym, date // 10000 y, count(*) d, sum(cds) cds, sum(nrows) nrows, sum(nrows) / sum(cds) per_cd from vq where kind = 'greeks1_1m' and chk = 'und0' group by all order by 1, 2")
show(con, '分钟 Greeks 总行数', "select sym, date // 10000 y, count(*) d, sum(cds) cds, sum(nrows) nrows, min(m0), max(m0) from bday_q where kind = 'greeks1_1m' group by all order by 1, 2")
show(con, '分钟 Greeks 与 1 分钟报价、标的价', "select sym, date // 10000 y, count(*) d, sum(nboth) nb, sum(qdiff) qd, sum(only_g) og, sum(only_q) oq, sum(und_multi) um, sum(und_zero) uz, count(*) filter (und_open = 0) open0, count(*) filter (abs(und_close / nullif(und_eod, 0) - 1) > 0.005) closefar, max(und_frun) fr, max(ums_max_lag) lag from bday_g1 group by all order by 1, 2")
show(con, '1 秒报价同时停住 60 秒以上、至少 2 只', "select date, count(*) syms, max(frun) longest, string_agg(sym || ':' || frun || '@' || printf('%02d:%02d', (frun_start // 3600000)::int, (frun_start % 3600000 // 60000)::int), ' ' order by frun desc)[1:160] eg from bday_q where kind = 'quoteb_1s' and frun >= 60 and frun < 600 group by 1 having count(*) >= 2 order by 1", 60)
show(con, '逐笔合计不到 EOD 九成的标的·日（窗口外成交）', "select sym, count(*) d, sum(evol - tvol)::bigint miss, min(date), max(date) from bday_te where evol > 10000 and tvol < 0.9 * evol and tvol > 0 group by 1 order by 3 desc", 30)
show(con, 'SPX、SPXW、VIX 逐笔合计占 EOD 的比例按年', "select sym, date // 10000 y, count(*) d, sum(tvol) / sum(evol) r, count(*) filter (tvol < 0.9 * evol) d90 from bday_te where sym in ('SPX', 'SPXW', 'VIX', 'VIXW', 'XSP', 'RUTW', 'NDXP') and evol > 0 group by all order by 1, 2", 80)
