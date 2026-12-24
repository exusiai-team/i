"""盘中报价变 0 的情况：按标的、按月；2026-05-07 以后为什么没有了。只用扫描结果。"""
from report_util import db, show

con = db()
show(con, '1 分钟盘中为 0：按标的', "select v.sym, count(distinct date) d, sum(cds) cds, sum(nrows) nrows, min(date), max(date) from vq v where chk = 'zero_mid' and kind = 'quote_1m' and cds >= 20 group by 1 order by 2 desc", 30)
show(con, '2025-10 起按月：NDX 类与 SPX 类', """select date // 100 ym, kind, case when sym in ('NDX', 'NDXP', 'XND') then 'NDX类' when sym in ('SPX', 'SPXW', 'VIX', 'RUT', 'RUTW') then 'SPX类' else '其他' end g, count(distinct sym || date) filter (chk = 'zero_mid') zd, sum(nrows) filter (chk = 'zero_mid') zr, sum(nrows) filter (chk = 'crossed') cr, sum(nrows) filter (chk = 'bid_noask') bn, sum(nrows) filter (chk = 'exp_lt_date') ex
    from vq where date >= 20251001 and kind in ('quote_1m', 'quoteb_1s') group by all order by 2, 3, 1""", 120)
show(con, '2026-04 到 06 按天：NDXP', "select q.date, q.kind, q.cds, q.novalid, q.frun, q.allzero, z.cds zc, z.nrows zr from bday_q q left join vq z on z.kind = q.kind and z.spec = q.spec and z.src = q.src and z.sym = q.sym and z.date = q.date and z.chk = 'zero_mid' where q.sym = 'NDXP' and q.kind = 'quote_1m' and q.date between 20260415 and 20260601 order by 1", 60)
show(con, '1 分钟报价为 0 的全天合约按月', "select date // 100 ym, sum(novalid) nov, sum(cds) cds from bday_q where kind = 'quote_1m' and date >= 20260101 group by 1 order by 1")
