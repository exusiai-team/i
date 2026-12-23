"""日线级第二批定点归因：标的价孤立跳点与默认值、持仓量只剩一部分的日子、过期合约行的到期日、代码换公司、整天缺而未登记。只打印计数与位置。"""
import sys
from pathlib import Path

from report_util import db, show

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None


def sec(k):
    return part is None or k in part


con.execute("create table u as select sym, date, max(und) und, any_value(s_par) sp, any_value(par_hs) hs from bday_x where und > 0 group by 1, 2")
con.execute("create table td as select date from bday_eod where src in ('extra', 'partial') group by 1 having count(distinct sym) > 200")
con.execute("create table ti as select date, row_number() over (order by date)::int i from td")
con.execute("create table w as select u.*, i, lag(und) over w p, lead(und) over w q, lag(i) over w pi, lead(i) over w qi from u join ti using (date) window w as (partition by sym order by date)")
if sec('und'):
    show(con, '标的价孤立跳点：前后两天接近、当天差 15% 以上，期权平价也不支持', """select sym, date, p, und, q, sp from w where p > 0 and q > 0 and abs(q / p - 1) < 0.12 and abs(und / p - 1) > 0.15 and abs(und / q - 1) > 0.15 and (sp is null or abs(sp - und) > 0.5 * abs(sp - (p + q) / 2)) and sym not in ('VIX', 'VIXW') order by date, sym""", 400)
    show(con, '同上，但期权平价支持当天价（真实波动，不算错）', """select count(*) n from w where p > 0 and q > 0 and abs(q / p - 1) < 0.12 and abs(und / p - 1) > 0.15 and abs(und / q - 1) > 0.15 and not (sp is null or abs(sp - und) > 0.5 * abs(sp - (p + q) / 2)) and sym not in ('VIX', 'VIXW')""")
    show(con, '标的价恰好 100、和前后都差很多', "select sym, date, p, und, q, sp from w where und = 100 and (abs(p / 100 - 1) > 0.1 or abs(q / 100 - 1) > 0.1) order by date", 60)
    show(con, '标的价和期权平价差 10 倍以上', "select sym, count(*) n, min(date), max(date), median(sp / und) r from w where sp > 0 and (sp / und > 5 or sp / und < 0.2) group by 1 order by 2 desc", 40)
    show(con, '标的价和平价差 15% 以上的连续段（≥ 3 天，去掉 VIX 类）', "select sym, count(*) n, min(date), max(date), median(sp / und) r, median(und) from w where sp > 0 and abs(sp / und - 1) > 0.15 and abs(sp - und) > 3 * hs and sym not in ('VIX', 'VIXW') group by 1 having count(*) >= 2 order by 2 desc", 60)
if sec('oi'):
    con.execute("create table o as select sym, date, max(n) n, max(oi) oi from bday_oi where src in ('extra', 'partial') group by 1, 2")
    con.execute("create table e as select sym, date, max(n) n from bday_eod where src in ('extra', 'partial') group by 1, 2")
    show(con, '持仓量合约数骤减、而 EOD 没有减少的日子', """with a as (select o.sym, date, o.n, e.n en, median(o.n) over (partition by o.sym order by date rows between 5 preceding and 1 preceding) p, median(o.n) over (partition by o.sym order by date rows between 1 following and 5 following) q, lag(e.n) over (partition by o.sym order by date) ep from o left join e using (sym, date))
        select date, count(*) syms, sum(n) n, sum(p)::bigint usual, string_agg(sym || ':' || n || '/' || p::int, ',' order by p desc)[1:900] eg from a where p >= 60 and q >= 60 and n < 0.5 * least(p, q) and en > 0.7 * ep group by 1 order by 2 desc, 1""", 40)
    show(con, 'EOD 合约数骤减、第二天又恢复的日子', """with a as (select sym, date, n, lag(n) over w p, lead(n) over w q from e window w as (partition by sym order by date)) select date, count(*) syms, string_agg(sym || ':' || n || '/' || p, ',' order by p desc)[1:300] eg from a where p >= 60 and q >= 60 and n < 0.6 * least(p, q) group by 1 order by 2 desc, 1""", 40)
if sec('exp'):
    show(con, '到期日早于交易日的行：例子', "select sym, date, exp, count(*) n, min(strike), max(strike), max(mag) from ex where kind = 'eod' and chk = 'exp_lt_date' group by all order by date, sym", 150)
if sec('reuse'):
    show(con, '代码中断 40 个交易日以上又出现（换公司或重新上市）', """with p as (select distinct sym, date from bday_eod where src in ('extra', 'partial') and n >= 1), a as (select sym, date, i, lag(date) over (partition by sym order by date) pd, lag(i) over (partition by sym order by date) pi from p join ti using (date))
        select a.sym, pd last_day, a.date again, i - pi - 1 gap, u1.und before_, u2.und after_ from a left join u u1 on u1.sym = a.sym and u1.date = pd left join u u2 on u2.sym = a.sym and u2.date = a.date where i - pi > 40 order by gap desc""", 120)
if sec('reg'):
    fs = [str(p) for p in Path('prev').rglob('c_remaining.parquet')]
    con.execute(f"create view rem as select distinct split_part(rel, '/', 1) ds, regexp_extract(rel, 'underlying=([^/]+)/', 1) sym, date from read_parquet({fs[-1:]})")
    con.execute("create table pd as select 'option_eod' ds, sym, date from bday_eod where src in ('extra', 'partial', 'remapped') union select 'option_oi', sym, date from bday_oi where src in ('extra', 'partial', 'remapped') union select 'option_greeks_eod', sym, date from bday_gk where src in ('extra', 'partial', 'remapped')")
    con.execute("create table sp as select sym, min(date) a, max(date) b from pd group by 1")
    con.execute("create table anyd as select distinct sym, date from pd")
    for ds in ('option_eod', 'option_oi', 'option_greeks_eod'):
        con.execute(f"create or replace temp table m as select s.sym, td.date, a.sym is not null other, r.sym is not null reg from (select sym, min(date) a, max(date) b from pd where ds = '{ds}' group by 1) s join td on td.date between s.a and s.b left join (select sym, date from pd where ds = '{ds}') p on p.sym = s.sym and p.date = td.date left join anyd a on a.sym = s.sym and a.date = td.date left join (select distinct sym, date from rem where ds = '{ds}') r on r.sym = s.sym and r.date = td.date where p.sym is null and td.date < 20261201")
        show(con, f'{ds} 首末日之间缺的标的·日：有没有登记、同日别的数据有没有', "select reg, other, count(*) n, count(distinct sym) syms, count(distinct date) d from m group by all order by 1, 2")
        show(con, f'{ds} 没登记、但同日别的数据有的日子', "select date, count(*) n, string_agg(sym, ',' order by sym)[1:200] from m where not reg and other group by 1 order by 2 desc, 1", 40)
        show(con, f'{ds} 没登记、但同日别的数据有：标的', "select sym, count(*) n, min(date), max(date) from m where not reg and other group by 1 order by 2 desc, 1", 60)
