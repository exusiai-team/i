"""开盘半小时后才有第一个报价的合约占比高的标的·日（整段没有报价，而不是报价停住）。只用扫描结果。"""
from report_util import db, show

con = db()
con.execute("create table x as select kind, spec, sym, date, cds, late_first lf, novalid nov, allzero az from bday_q where kind in ('quote_1m', 'quoteb_1s') and cds >= 10 and late_first >= 0.2 * (cds - novalid) and late_first >= 5")
show(con, '按天', "select date, kind, count(distinct sym) syms, string_agg(distinct sym || ':' || lf || '/' || cds, ' ') [1:200] eg, max(az) az from x group by 1, 2 order by 1, 2", 200)
show(con, '按标的', "select sym, count(distinct date) d, min(date), max(date) from x group by 1 order by 2 desc", 80)
show(con, '中途变 0 的合约占 20% 以上的标的·日', "select v.kind, v.date, count(distinct v.sym) syms, string_agg(distinct v.sym || ':' || v.cds || '/' || q.cds, ' ')[1:200] eg from vq v join bday_q q using (kind, spec, src, sym, date) where v.chk = 'zero_mid' and q.cds >= 10 and v.cds >= 0.2 * q.cds group by 1, 2 having count(distinct v.sym) >= 1 order by 3 desc, 2", 120)
