"""跨阶段对照：缺口清单与实际、未登记的缺日、无数据标记与别的数据集、标的价与雅虎日线和分钟 K 线、日历。只打印计数与位置。"""
import sys
from pathlib import Path

from report_util import db, show

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None
for t in ('c_remaining', 'c_nodata', 'c_files', 'c_mon', 'c_yf', 'c_kday', 'c_cal', 'c_exp', 'c_gapcheck', 'c_gaps'):
    fs = [str(p) for p in Path('prev').rglob(f'{t}.parquet')]
    if fs:
        con.execute(f"create view {t} as select * from read_parquet({fs[-1:]})")
    else:
        print('缺结果', t)


def sec(k):
    return part is None or k in part


# 每个（数据集, 规格, 标的, 日）有没有行
con.execute("""create table pres as
    select 'option_eod' ds, spec, src, sym, date, n::bigint n from bday_eod union all select 'option_oi', spec, src, sym, date, n from bday_oi union all select 'option_greeks_eod', spec, src, sym, date, n from bday_gk
    union all select case kind when 'tq' then 'option_trade_quote' when 'quoteb_1s' then 'option_quoteb_1s' when 'greeks1_1m' then 'option_greeks1_1m' else 'option_quote_1m' end, spec, src, sym, date, cds from bday_q""")
con.execute("create table td as select date from bday_eod where src in ('extra', 'partial') group by date having count(distinct sym) > 200")
if sec('rem'):
    con.execute(r"""create table rr as select split_part(rel, '/', 1) ds, regexp_extract(rel, 'underlying=([^/]+)/', 1) sym, regexp_extract(rel, '/([^/]+)$', 1) nm, date, why, rel from c_remaining""")
    con.execute(r"""create table r2 as select *, regexp_replace(substr(nm, length(sym) + 2), '_\d{6}(-\d{6})?(\.parquet|\.nodata)?$', '') spec from rr""")
    show(con, '整天缺口清单：文件里现在到底有没有', """select r2.ds, count(*) n, count(p.n) has_rows, count(distinct r2.sym) filter (p.n is not null) syms from r2 left join (select ds, spec, sym, date, max(n) n from pres where src = 'extra' group by all) p on p.ds = r2.ds and p.spec = r2.spec and p.sym = r2.sym and p.date = r2.date group by 1 order by 1""")
    show(con, '清单说缺、文件里有', """select r2.ds, r2.spec, r2.sym, r2.date, p.n from r2 join (select ds, spec, sym, date, max(n) n from pres where src = 'extra' group by all) p on p.ds = r2.ds and p.spec = r2.spec and p.sym = r2.sym and p.date = r2.date order by 1, 3, 4""", 80)
    # 每个数据集内部：首末日之间缺的交易日，按是否登记分开
    con.execute("""create table gapd as with b as (select distinct ds, spec, sym, date from pres where src in ('extra', 'partial')), s as (select ds, spec, sym, min(date) a, max(date) b from b group by all)
        select s.ds, s.spec, s.sym, td.date from s join td on td.date between s.a and s.b left join b on b.ds = s.ds and b.spec = s.spec and b.sym = s.sym and b.date = td.date where b.sym is null""")
    con.execute("create table anyd as select distinct sym, date from pres where src = 'extra'")
    con.execute("""create table g2 as select g.*, r2.sym is not null reg, a.sym is not null other, m.sym is not null has_month from gapd g left join (select distinct ds, spec, sym, date from r2) r2 using (ds, spec, sym, date) left join anyd a using (sym, date)
        left join c_mon m on m.ds = g.ds and m.spec = g.spec and m.sym = g.sym and m.ym = g.date // 100""")
    show(con, '首末日之间缺的标的·交易日：是否在清单、同日别的数据集有没有、当月有没有文件', "select ds, spec, reg, other, has_month, count(*) n, count(distinct sym) syms, count(distinct date) d, min(date), max(date) from g2 group by all order by 1, 2, 6 desc", 100)
    show(con, '当月有文件、同日别的数据集有、却没登记', "select ds, spec, date, count(*) n, string_agg(sym, ',' order by sym)[1:140] from g2 where not reg and other and has_month group by all order by 4 desc", 100)
    show(con, '当月有文件、所有数据集都没有、没登记', "select ds, spec, date // 100 ym, count(*) n, string_agg(distinct sym, ',')[1:140] from g2 where not reg and not other and has_month group by all order by 4 desc", 80)
if sec('nodata'):
    show(con, '整月无数据标记、别的数据集有数据：按数据集与年', "select ds, spec, ym // 100 y, count(*) n, count(distinct sym) syms from c_nodata group by all order by 1, 2, 3", 80)
    show(con, '按标的（月数多的）', "select ds, sym, count(*) n, min(ym), max(ym), string_agg(distinct others, ' | ')[1:80] from c_nodata group by all order by 3 desc", 120)
    show(con, 'Greeks EOD 整月没有而 EOD 当月有多少行', """select n.ds, n.ym // 100 y, count(distinct (n.sym, n.ym)) sm, sum(e.n) eod_rows, sum(e.v) eod_vol from c_nodata n join (select sym, date // 100 ym, sum(n) n, sum(vol) v from (select sym, date, max(n) n, max(vol) vol from bday_eod where src = 'extra' group by 1, 2) group by 1, 2) e on e.sym = n.sym and e.ym = n.ym group by all order by 1, 2""", 60)
if sec('und'):
    con.execute("""create table uy as select x.sym, x.date, x.und, x.s_par, x.par_hs, y.close yc, y.adj ya from bday_x x join (select sym, (year(date) * 10000 + month(date) * 100 + day(date))::int date, any_value(close) as close, any_value(adj) adj from c_yf group by 1, 2) y
        on y.date = x.date and (y.sym = x.sym or (x.sym in ('SPX', 'SPXW') and y.sym = '_GSPC') or (x.sym = 'VIX' and y.sym = '_VIX') or (x.sym in ('NDX', 'NDXP') and y.sym = '_NDX') or (x.sym in ('RUT', 'RUTW') and y.sym = '_RUT')) where x.und > 0""")
    show(con, '标的价与雅虎收盘：比值中位数附近', """with m as (select *, median(und / yc) over (partition by sym order by date rows between 10 preceding and 10 following) r from uy) select sym, count(*) d, count(*) filter (abs(und / yc / r - 1) > 0.005) off05, count(*) filter (abs(und / yc / r - 1) > 0.02) off2, count(distinct round(r, 2)) lv, string_agg(distinct round(r, 2)::varchar, ',')[1:60], min(date), max(date) from m group by 1 order by 4 desc""", 90)
    show(con, '差 2% 以上的日子', """with m as (select *, median(und / yc) over (partition by sym order by date rows between 10 preceding and 10 following) r from uy) select sym, date, und / yc / r - 1 off, s_par / yc / r - 1 par_off from m where abs(und / yc / r - 1) > 0.02 order by date, sym""", 120)
    show(con, '标的价像雅虎前一天', """with m as (select *, median(und / yc) over (partition by sym order by date rows between 10 preceding and 10 following) r, lag(yc) over (partition by sym order by date) py, lead(yc) over (partition by sym order by date) ny from uy)
        select date // 10000 y, count(*) n, count(*) filter (abs(und / r / yc - 1) > 0.01 and abs(und / r / py - 1) < 0.002) prev_, count(*) filter (abs(und / r / yc - 1) > 0.01 and abs(und / r / ny - 1) < 0.002) next_ from m group by 1 order by 1""")
if sec('cal'):
    show(con, 'ThetaData 日历与实际有数据的日子', "select c.fn, c.date, c.type, c.open, c.close, t.date is not null has_data from c_cal c left join td t on t.date = replace(c.date::varchar, '-', '')::int order by 2", 120)
    show(con, '半日市：1 分钟报价最长静止段', "select c.date, c.type, c.close, count(q.sym) syms, median(q.frun_start) / 3600000.0 st, median(q.frun) from c_cal c join bday_q q on q.date = replace(c.date::varchar, '-', '')::int and q.kind = 'quote_1m' where c.type not ilike '%full%' group by all order by 1", 40)
