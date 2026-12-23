"""日线级结果的定点归因：收盘报价整天为 0、整天没有成交量、盘中快照当收盘、过期合约行、重复持仓、周末行。只打印计数与位置。"""
import sys

from report_util import db, show

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None


def sec(k):
    return part is None or k in part


con.execute("""create table ue as select sym, date, max(n) n, max(vol) vol, max(nvol) nvol, max(noquote) nq, min(cr_min) c0, max(cr_max) c1 from bday_eod where src in ('extra', 'partial') group by 1, 2""")
con.execute("create table td as select date, count(*) k from ue group by 1 having k > (select 0.3 * median(k) from (select count(*) k from ue group by date))")
con.execute("create table ti as select date, row_number() over (order by date) i from td")
if sec('zero'):
    con.execute("create table zq as select sym, date, n, nq, vol from ue where n >= 20 and nq > 0.5 * n and date <> 20190202")
    con.execute("create table cq as select distinct sym, date from bday_cq")
    show(con, '收盘报价过半为 0：按标的', "select zq.sym, count(*) d, count(cq.sym) rebuilt_d, sum(nq) nq, sum(n) n, min(zq.date), max(zq.date), sum(vol) vol from zq left join cq using (sym, date) group by 1 order by 2 desc", 60)
    show(con, '收盘报价过半为 0：标的·年的天数', "select sym, date // 10000 y, count(*) d, sum(nq) nq, count(distinct date // 100) mths, (select count(*) from ue where ue.sym = zq.sym and ue.date // 10000 = zq.date // 10000) of_d from zq where sym in (select sym from zq group by 1 having count(*) >= 3) group by all order by 1, 2", 120)
    show(con, '收盘报价过半为 0：标的·月（≥ 3 天的标的，还没补的）', "select sym, string_agg(ym || ':' || d, ' ' order by ym) mths from (select zq.sym, zq.date // 100 ym, count(*) d from zq left join cq using (sym, date) where cq.sym is null and zq.sym in (select sym from zq group by 1 having count(*) >= 3) group by all) group by 1 order by 1", 60)
    show(con, '收盘报价过半为 0：零星的', "select sym, date, n, nq, vol from zq where sym in (select sym from zq group by 1 having count(*) < 3) order by date, sym", 200)
if sec('novol'):
    show(con, '全市场成交量异常低的日子（各标的有成交合约数合计不到前后 5 日中位的四成）', """with a as (select date, count(*) syms, sum(n) n, sum(nvol) nvol, sum(vol) vol, min(c0) / 3600000.0 c0, median(c0) / 3600000.0 cm from ue join td using (date) group by 1), b as (select *, median(nvol) over (order by date rows between 5 preceding and 5 following) m, median(vol) over (order by date rows between 5 preceding and 5 following) mv from a)
        select date, syms, n, nvol, m, vol, mv, c0, cm from b where nvol < 0.4 * m or vol < 0.4 * mv order by date""", 80)
    show(con, '单只标的整天没有成交、前后都很活跃', """with a as (select ue.*, median(nvol) over (partition by sym order by date rows between 5 preceding and 1 preceding) p, median(nvol) over (partition by sym order by date rows between 1 following and 5 following) q from ue)
        select date, count(*) syms, string_agg(sym || ':' || nvol || '/' || p::int, ',' order by p desc)[1:200] from a where p >= 30 and q >= 30 and nvol < 0.1 * least(p, q) group by 1 order by 2 desc, 1""", 80)
if sec('early'):
    show(con, '创建时刻早于 13:00 的日子', "select date, count(*) syms, sum(n) nrows, min(c0) / 3600000.0 a, median(c0) / 3600000.0 m, max(c0) / 3600000.0 b, count(*) filter (c1 < 46800000) whole_day, string_agg(sym, ',' order by n desc)[1:160] from ue where c0 < 46800000 group by 1 order by 1", 80)
    show(con, '创建时刻 13:00 到 16:00 的日子（半日市除外）', "select date, count(*) syms, sum(n) nrows, min(c0) / 3600000.0 a, median(c0) / 3600000.0 m, string_agg(sym, ',' order by n desc)[1:120] from ue where c0 >= 46800000 and c0 < 57600000 group by 1 order by 3 desc", 60)
if sec('exp'):
    show(con, '到期日早于交易日的行', "select date, kind, count(distinct sym) syms, sum(n) n, string_agg(sym || ':' || n, ',' order by n desc)[1:300] from vday where chk = 'exp_lt_date' and kind in ('eod', 'gk') group by all order by 1, 2", 80)
    show(con, '同日重复持仓', "select date, count(*) syms, sum(dup) dup, sum(n) n, string_agg(sym, ',' order by dup desc)[1:200] from bday_oi where dup > 0 and src = 'extra' group by 1 order by 1", 80)
    show(con, '周末日期的行', "select kind, date, count(distinct sym) syms, sum(n) n, string_agg(distinct sym, ',')[1:160] from vday where chk = 'date_weekend' group by all order by 1, 2", 60)
    show(con, '周末日期的 EOD：成交与报价', "select date, count(*) syms, sum(n) n, sum(nvol) nvol, sum(vol) vol, sum(nq) nq from ue where isodow(strptime(date::varchar, '%Y%m%d')) >= 6 group by 1 order by 1")
    show(con, '持仓量首次出现 0 的日子', "select date, count(*) syms, sum(oi0) z, sum(n) n from bday_oi where src = 'extra' and date between 20181115 and 20181215 group by 1 order by 1", 40)
    show(con, '标的价为 0', "select sym, date, sum(n) n from vday where kind = 'gk' and chk = 'und0' group by all order by 2, 1", 60)
if sec('list'):
    for r in con.execute("select zq.sym, zq.date, n, nq, vol from (select sym, date, n, nq, vol from ue where n >= 20 and nq > 0.5 * n and date <> 20190202) zq left join (select distinct sym, date from bday_cq) cq using (sym, date) where cq.sym is null order by 1, 2").fetchall():
        print('ZQ', *r)
    for r in con.execute("select sym, date, n, c0 / 3600000.0 h, vol from ue where c1 < 57500000 and isodow(strptime(date::varchar, '%Y%m%d')) < 6 order by 2, 1").fetchall():
        print('EARLY', r[0], r[1], r[2], round(r[3], 2), r[4])
