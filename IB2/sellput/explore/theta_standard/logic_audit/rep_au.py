"""全量盘中结果里几处要列全的日子：多只标的同时买价高于卖价、秒级同时停住、报价中途变 0、零星整天没有报价。只打印计数与位置。"""
from report_util import db, show

con = db()
show(con, '1 分钟：15 只以上标的同时买价高于卖价的日子', "select date, count(distinct sym) syms, sum(cds)::bigint cds, sum(nrows)::bigint nrows, string_agg(distinct sym, ' ')[1:90] eg from vq where kind = 'quote_1m' and chk = 'crossed' and src = 'extra' group by 1 having count(distinct sym) >= 15 order by 4 desc", 45)
show(con, '买价高于卖价：行数按年占比', "select kind, date // 10000 y, sum(nrows)::bigint n from vq where chk = 'crossed' group by all order by 1, 2")
show(con, '1 秒：8 只以上同时停住 60 秒以上', "select date, count(*) syms, max(frun) longest, median(frun) med, string_agg(sym || ':' || frun || '@' || printf('%02d:%02d', (frun_start // 3600000)::int, (frun_start % 3600000 // 60000)::int), ' ' order by frun desc)[1:100] eg from bday_q where kind = 'quoteb_1s' and frun >= 60 and frun_start < 46000000 or kind = 'quoteb_1s' and frun >= 60 and frun < 3000 group by 1 having count(*) >= 8 order by 1", 60)
show(con, '1 分钟：10 只以上标的中途报价变 0', "select date, count(distinct sym) syms, sum(cds)::bigint cds, sum(nrows)::bigint nrows from vq where kind = 'quote_1m' and chk = 'zero_mid' group by 1 having count(distinct sym) >= 10 order by 2 desc", 30)
show(con, '1 分钟：某标的整天过半合约没有报价（除元旦圣诞）', "select sym, date, sum(novalid) nov, sum(cds) cds from bday_q where kind = 'quote_1m' and spec like '%dte45' and novalid > 0.3 * cds and cds >= 20 and date not in (20221226, 20230102, 20231225, 20240101, 20241225, 20250101, 20251225, 20260101) group by all order by 2", 60)
show(con, 'RUT、RUTW 2026-02 的逐笔与 EOD', "select sym, date, tvol, evol, nboth, only_e, only_t from bday_te where sym in ('RUT', 'RUTW') and date between 20260203 and 20260213 order by 1, 2")
show(con, 'RUT 2026-02 EOD', "select sym, date, max(n) n, max(vol) vol, max(noquote) nq, max(lt_max) / 3600000.0 lt from bday_eod where sym in ('RUT', 'RUTW') and date between 20260204 and 20260212 group by 1, 2 order by 1, 2")
