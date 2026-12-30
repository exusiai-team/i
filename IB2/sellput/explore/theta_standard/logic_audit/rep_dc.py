"""12-23 以后几天的最后几个疑点：逐笔比 EOD 少的量是不是都在盘前盘后、有持仓没有 EOD 的合约、前一天有成交却没有持仓量的合约、12 月停更的标的。只读，只打印计数、日期与标的。

用法：rep_dc.py <要查的第一天 MMDD>
"""
import re
import sys
from pathlib import Path

import common as C
from report_util import db, show
from sqlx import lst

D0 = int('2026' + sys.argv[1])
con = db()
con.execute("set preserve_insertion_order=false; set temp_directory='ddtmp'")
allr = [r for r in C.listing('partial/2026-12/') if '/pool2' not in r[0]]
rows = [r for r in allr if r[0].endswith('.parquet')]
SYM = "regexp_extract(filename, 'underlying=([^/]+)/', 1) sym"
K = 'date::int date, expiration::int exp, strike, "right" cp'


def rd(ds, frm='1218'):
    ps = [r[0] for r in rows if (m := re.search(r'2026-12/([^/]+)/\d{4}-(\d{4})/([^/]+)/underlying=([^/]+)/', r[0])) and m[3] == ds and m[2] >= frm]
    g = {}
    for i in range(0, len(ps), 500):
        g.update(C.fetch(ps[i:i + 500], Path('dl')))
    return f'read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false, filename = true)'


con.execute(f'create table e as select distinct {SYM}, {K}, volume vol, "count" cnt, "open" op, last_trade_ms_of_day lt from {rd("option_eod")}')
con.execute(f"create table o as select distinct {SYM}, {K}, open_interest oi from {rd('option_oi')}")
con.execute(f"create table t as select {SYM}, {K}, count(*) n, sum(size)::bigint vol, max(ms_of_day) tl from {rd('option_trade_quote')} group by all")
con.execute("create table d as select e.*, coalesce(t.vol, 0) tv, coalesce(t.n, 0) tn, tl from e left join t using (sym, date, exp, strike, cp) where e.sym in (select sym from t) and e.vol > 0")
show(con, '逐笔一笔没有、EOD 有成交的合约：最后成交在什么时候', "select date, count(*) n, count(*) filter (lt < 34200000) pre, count(*) filter (lt > 58500000) post, count(*) filter (lt between 34200000 and 58500000) inside, count(*) filter (lt = 0) lt0, sum(vol)::bigint vol from d where tn = 0 group by 1 order by 1")
show(con, '逐笔少了的合约：EOD 最后成交与逐笔最后成交是否同一刻', "select date, count(*) n, count(*) filter (lt = tl) same_last, count(*) filter (lt > tl) later, count(*) filter (lt > 58500000) after1615, count(*) filter (lt > tl and lt <= 58500000) later_in, sum(vol - tv)::bigint dv, sum(vol)::bigint v from d where tn > 0 and tn < cnt group by 1 order by 1")
show(con, '以前各月：只有盘前成交、价格是 0 的合约（日线）', "select date // 100 ym, kind, count(distinct sym) syms, sum(n)::bigint n from vday where chk in ('vol_px0', 'lt_early') and kind = 'eod' and date >= 20260501 and chk = 'vol_px0' group by all order by 1", 40)
show(con, '以前各天：逐笔少于 EOD 的合约占比（SPY、QQQ、NVDA、TSLA、AAPL）', "select date, sum(t_lt)::bigint lt, sum(nboth)::bigint n, sum(t_lt) / sum(nboth) r from bday_te where sym in ('SPY', 'QQQ', 'NVDA', 'TSLA', 'AAPL') and spec like '%dteNone%' and date between 20261001 and 20261110 group by 1 order by 1", 40)
con.execute(f"create table dd as select sym, date, sum(vol) ev, sum(tv) tv, sum(cnt) ec, sum(tn) tn from d where date >= {D0} group by 1, 2")
con.execute("create table dr as select date, sym, 1 - tv / ev r, row_number() over (partition by date order by 1 - tv / ev desc) k from dd where ev > 2000")
show(con, '各标的的量差占比（最大的 15 只）', "select date, string_agg(sym || ':' || round(100 * r, 2) || '%', ' ' order by r desc) from dr where k <= 15 group by 1 order by 1")
# 有持仓、没有 EOD
con.execute("create table p as select sym, exp, strike, cp, min(date) e0, max(date) e1 from e group by all")
con.execute("create table x as select o.sym, o.date, o.exp, o.oi, p.e0, p.e1 from o anti join e using (sym, date, exp, strike, cp) left join p using (sym, exp, strike, cp) where o.exp >= o.date")
show(con, '有持仓没有 EOD：按到期日，EOD 里这些合约之前、之后有没有', "select date, sym, exp, count(*) n, sum(oi)::bigint oi, count(*) filter (e0 < date) before_, count(*) filter (e1 > date) after_, count(*) filter (e0 is null) never_ from x where date >= 20261221 group by all order by 1, 2, 3", 80)
show(con, 'NVDX 每天的 EOD 与持仓', "select date, 'eod' k, count(*) n, count(distinct exp) exps, count(distinct strike) ks, min(strike) k0, max(strike) k1 from e where sym = 'NVDX' group by all union all select date, 'oi', count(*), count(distinct exp), count(distinct strike), min(strike), max(strike) from o where sym = 'NVDX' group by all order by 1, 2")
# 前一天有成交、今天没有持仓量
show(con, '前一天有成交、今天还没到期、今天没有持仓量的合约', """with x as (select distinct date from e), n as (select date, lead(date) over (order by date) nx from x) select n.nx date, count(*) n, count(*) filter (o.sym is null) no_oi, count(distinct e.sym) filter (o.sym is null) syms, sum(e.vol) filter (o.sym is null)::bigint vol, string_agg(distinct e.sym, ' ') filter (o.sym is null)[1:200] eg
    from e join n using (date) left join o on o.sym = e.sym and o.date = n.nx and o.exp = e.exp and o.strike = e.strike and o.cp = e.cp where n.nx is not null and e.vol > 0 and e.exp > e.date and e.exp >= n.nx group by 1 order by 1""")
# 停更的标的
seg = {}
for p, s, h, u in allr:
    m = re.match(r'partial/2026-12/(pool-eod|eod|long13-eod)/(\d{4}-\d{4})/[^/]+/underlying=([^/]+)/', p)
    if m and p.endswith('.parquet'):
        seg.setdefault(m[3], set()).add(m[2])
    elif m:
        seg.setdefault(m[3], set())
con.execute('create table dn (sym varchar, k int)')
con.executemany('insert into dn values (?, ?)', [(s, len(v)) for s, v in seg.items()])
show(con, '12 月下载名单里、12 月一天数据都没有的标的：最后一天是哪天', "select last // 100 ym, count(*) n, string_agg(sym || ':' || last, ' ' order by last desc, sym)[1:600] eg from (select sym, max(date) last from bday_eod join dn using (sym) where k = 0 group by 1) group by 1 order by 1 desc", 14)
show(con, '12 月中途停掉的标的', f"select sym, max(date) last, any_value(k) segs from (select sym, date from bday_eod where date >= 20261201 union all select sym, date from e) join dn using (sym) group by 1 having max(date) < 20261228 order by 2")
