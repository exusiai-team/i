"""持仓量的两个疑点：前一天新挂、有成交的合约第二天没有持仓量，是不是一直这样；特别分红等调整日前后，持仓量里新旧两套行权价是不是各记了一遍。只读，只打印计数、日期与标的。

用法：rep_dd.py <要查的第一天 MMDD>
"""
import re
from pathlib import Path

import common as C
from report_util import db, show
from sqlx import lst

con = db()
con.execute("set preserve_insertion_order=false; set temp_directory='ddtmp'")
rows = [r for r in C.listing('partial/2026-12/') if '/pool2' not in r[0] and r[0].endswith('.parquet')]
SYM = "regexp_extract(filename, 'underlying=([^/]+)/', 1) sym"
K = 'date::int date, expiration::int exp, strike, "right" cp'


def rd(ds, frm='1201'):
    ps = [r[0] for r in rows if (m := re.search(r'2026-12/([^/]+)/\d{4}-(\d{4})/([^/]+)/underlying=([^/]+)/', r[0])) and m[3] == ds and m[2] >= frm]
    g = {}
    for i in range(0, len(ps), 500):
        g.update(C.fetch(ps[i:i + 500], Path('dl')))
    return f'read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false, filename = true)'


con.execute(f'create table e as select distinct {SYM}, {K}, volume vol from {rd("option_eod")}')
con.execute(f"create table o as select distinct {SYM}, {K}, open_interest oi from {rd('option_oi')}")
con.execute('create table x as select date, lag(date) over (order by date) pd, lead(date) over (order by date) nx from (select distinct date from e)')
con.execute('create table f as select sym, exp, strike, cp, min(date) f from e group by all')
con.execute("""create table m as select x.date, e.sym, e.exp, e.strike, e.cp, e.vol, f.f = e.date newly, o.sym is null no_oi, o2.sym is not null next_has, coalesce(o2.oi, 0) oi2 from e join x on x.pd = e.date join f using (sym, exp, strike, cp)
    left join o on o.sym = e.sym and o.date = x.date and o.exp = e.exp and o.strike = e.strike and o.cp = e.cp left join o o2 on o2.sym = e.sym and o2.date = x.nx and o2.exp = e.exp and o2.strike = e.strike and o2.cp = e.cp
    where e.vol > 0 and e.exp > e.date and e.exp >= x.date""")
show(con, '前一天有成交、当天没有持仓量：是不是前一天才挂出来，再后一天有没有', "select date, count(*) n, count(*) filter (newly) newly, count(*) filter (newly and no_oi) newly_no, count(*) filter (not newly and no_oi) old_no, sum(vol) filter (no_oi)::bigint vol, count(*) filter (no_oi and next_has) next_has, sum(oi2) filter (no_oi)::bigint oi2, count(distinct sym) filter (no_oi) syms from m group by 1 order by 1")
show(con, '不是新挂、却没有持仓量的', "select date, sym, count(*) n, sum(vol)::bigint vol, sum(oi2)::bigint oi2, count(*) filter (next_has) nx from m where no_oi and not newly group by all order by 1, 3 desc", 60)
show(con, '以前每天：老合约有成交而没有持仓量（全部日线标的）', "select date, count(distinct sym) syms, sum(only_e_o_vol)::bigint n, sum(only_o)::bigint only_o from bday_x where date between 20261015 and 20261217 group by 1 order by 1", 60)
# 调整日：旧行权价和新行权价
con.execute("create table w as select o.sym, o.date, count(*) n, count(e.sym) hit, sum(o.oi)::bigint oi, sum(o.oi) filter (e.sym is not null)::bigint oi_hit, sum(o.oi) filter (e.sym is null)::bigint oi_miss from o left join e using (sym, date, exp, strike, cp) where o.exp > o.date group by all")
show(con, '持仓量里两成以上合约当天 EOD 没有', "select * from w where n - hit >= 10 and n - hit > 0.2 * n order by date, sym", 80)
for s in ('NVDX', 'LAMR', 'VIPS'):
    show(con, f'{s} 每天', f"select coalesce(a.date, b.date) date, a.n eod, b.n oi_n, b.hit, b.oi, b.oi_hit, b.oi_miss from (select date, count(*) n from e where sym = '{s}' and exp > date group by 1) a full join (select * from w where sym = '{s}') b on a.date = b.date order by 1")
show(con, '以前：持仓量里两成以上、至少 10 个未到期合约 EOD 没有的标的·日，按年', "select date // 10000 y, count(*) n, count(distinct sym) syms, count(*) filter (both_eo = 0) none, sum(only_o)::bigint rows_ from bday_x where only_o >= 10 and only_o > 0.2 * (only_o + coalesce(both_eo, 0)) group by 1 order by 1")
show(con, '以前：其中新旧各一套（没对上的和对上的差不多多）', "select date // 10000 y, count(*) n, count(distinct sym) syms, string_agg(sym || ':' || date, ' ' order by date desc)[1:300] eg from bday_x where only_o >= 10 and both_eo >= 10 and only_o between 0.7 * both_eo and 1.4 * both_eo group by 1 order by 1")
