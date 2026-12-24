"""分红、拆股调整当天，日线是用带数字的代码找回来的那些核心标的：盘中数据那天有没有。只用扫描结果。"""
from report_util import db, show

con = db()
D = '''BABA 20240613,BABA 20250612,DELL 20211102,GME 20251003,MARA 20190408,PFE 20201117,SQQQ 20170112,SQQQ 20190524,SQQQ 20200818,SQQQ 20220113,SQQQ 20241107,SQQQ 20251120,TSLL 20251210,USO 20200429,UVXY 20160725,UVXY 20170112,UVXY 20170717,UVXY 20180918,UVXY 20210526,UVXY 20230623,UVXY 20240411,UVXY 20251120,XLF 20160919'''
con.execute("create table w as select * from (values " + ','.join(f"('{s}', {d})" for s, d in (x.split() for x in D.split(','))) + ") t(sym, date)")
show(con, '那天的盘中数据：每类的合约数和没有报价的合约数', """select w.sym, w.date, coalesce(q.kind, '全无') kind, max(q.spec) spec, sum(q.cds) cds, sum(q.novalid) novalid from w left join bday_q q using (sym, date) group by all order by 1, 2, 3""", 120)
show(con, '同一标的前后 7 天的逐笔张数与 EOD', """select w.sym, w.date gap, string_agg((t.date % 10000) || ':' || t.tvol::bigint || '/' || t.evol::bigint, ' ' order by t.date) days from w join bday_te t on t.sym = w.sym and t.date between w.date - 7 and w.date + 7 group by all order by 1, 2""", 60)
show(con, '整天没有报价的合约占 90% 以上的所有标的·日', "select kind, spec, sym, date, cds, novalid from bday_q where novalid >= 0.9 * cds and cds >= 10 and kind <> 'tq' order by date, sym", 200)
