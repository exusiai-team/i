"""指数期权 EOD 的最后成交时刻逐月变化（判断收盘时点是不是从 16:15 改成了 17:00），以及报价对得上 16:15 的比例逐日变化。只打印计数。用 a 和 b 两次的结果。"""
from report_util import db, show

con = db()
show(con, 'EOD 最晚成交时刻逐月', """select sym, string_agg(ym || ':' || round(lt, 2) || '/' || round(mx, 2), ' ' order by ym) x from (select sym, date // 100 ym, median(lt_max) / 3600000.0 lt, max(lt_max) / 3600000.0 mx from bday_eod where src in ('extra', 'partial') and sym in ('SPX', 'SPXW', 'XSP', 'VIX', 'VIXW', 'NDX', 'NDXP', 'RUT', 'RUTW', 'OEX') and date > 20201000 and lt_max > 0 group by all) group by 1 order by 1""")
show(con, 'SPXW、SPX、RUTW 对得上 16:15 的比例，逐日', """select sym, string_agg((date % 10000)::varchar || ':' || round(100.0 * eq1615 / nboth)::int, ' ' order by date) x from bday_qe where spec like '%dte45' and nboth > 50 and ((sym in ('SPXW', 'SPX') and date between 20220401 and 20220520) or (sym = 'RUTW' and date between 20201001 and 20201130)) group by 1""")
show(con, '改收盘时点的标的：16:00 相同比例从 95% 以上掉到 80% 以下的第一个月', """with m as (select sym, date // 100 ym, sum(eq16) / sum(nboth) r from bday_qe where spec like '%dte45' and src = 'extra' group by all having sum(nboth) > 500), a as (select *, lag(r) over (partition by sym order by ym) p, lag(ym) over (partition by sym order by ym) pm from m) select sym, pm, p, ym, r from a where abs(r - p) > 0.2 order by 1, 4""", 80)
