"""1 分钟报价里整天没有报价的合约占 3% 以上的标的·日，按天列出。只用扫描结果。"""
from report_util import db, show

con = db()
con.execute("create table x as select sym, spec, src, date, cds, novalid from bday_q where kind = 'quote_1m' and spec like '%dte45' and date not in (20221226, 20230102, 20231225, 20240101, 20241225, 20250101, 20251225, 20260101)")
show(con, '整天没有报价的合约占 3% 以上（≥ 10 个）', "select sym, date, novalid nov, cds, round(novalid / cds, 3) r from x where novalid >= 10 and novalid >= 0.03 * cds order by date, sym", 150)
show(con, '按年合计', "select date // 10000 y, sum(novalid) nov, count(*) filter (novalid > 0) d from x group by 1 order by 1")
show(con, '1 秒同样的情况', "select sym, date, novalid nov, cds from bday_q where kind = 'quoteb_1s' and novalid >= 2 order by date, sym", 60)
