"""12-23 以后几天的疑点逐个细看：逐笔比 EOD 少的量、逐笔有没有同时断档、提前收盘日的 Greeks 和静止报价与往年是否一样、OEX 持仓量没动、停更的标的、倒挂集中在哪几分钟。只读，只打印计数、日期与标的。

用法：rep_db.py <要查的第一天 MMDD>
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
rows = [r for r in C.listing('partial/2026-12/') if r[0].endswith('.parquet') and '/pool2' not in r[0]]
SYM = "regexp_extract(filename, 'underlying=([^/]+)/', 1) sym"
K = 'date::int date, expiration::int exp, strike, "right" cp'
D8 = 'make_date(({0} // 10000)::int, (({0} // 100) % 100)::int, ({0} % 100)::int)'
DTE = f"({D8.format('exp')} - {D8.format('date')})"


def rd(ds, frm='1218', syms=None):
    ps = [r[0] for r in rows if (m := re.search(r'2026-12/([^/]+)/\d{4}-(\d{4})/([^/]+)/underlying=([^/]+)/', r[0])) and m[3] == ds and m[2] >= frm and (not syms or m[4] in syms)]
    g = {}
    for i in range(0, len(ps), 500):
        g.update(C.fetch(ps[i:i + 500], Path('dl')))
    return f'read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false, filename = true)'


con.execute(f'''create table e as select distinct {SYM}, {K}, bid, ask, "open", high, low, "close", volume vol, "count" cnt from {rd('option_eod')}''')
con.execute(f"create table o as select distinct {SYM}, {K}, open_interest oi from {rd('option_oi')}")
con.execute(f"create table g as select distinct {SYM}, {K}, bid, ask, implied_volatility iv, delta, underlying_price s, underlying_ms_of_day ums from {rd('option_greeks_eod')}")
con.execute(f"create table t0 as select {SYM}, {K}, ms_of_day ms, size, condition cond from {rd('option_trade_quote')}")
# 1 逐笔与 EOD 的量差
show(con, '以前的逐笔与 EOD：最近 13 个月，按月', "select date // 100 ym, src, count(distinct sym) syms, sum(nboth)::bigint n, sum(vol_eq)::bigint veq, sum(t_lt)::bigint lt, sum(t_gt)::bigint gt, sum(tvol) / sum(evol) r, sum(tcnt) / sum(ecnt) rc from bday_te where date >= 20251101 and spec like '%dteNone%' group by all order by 1, 2", 60)
show(con, '以前的逐笔与 EOD：2026-11-20 以后按天', "select date, src, count(distinct sym) syms, sum(nboth)::bigint n, sum(vol_eq)::bigint veq, sum(t_lt)::bigint lt, sum(t_gt)::bigint gt, sum(tvol) / sum(evol) r, sum(tcnt) / sum(ecnt) rc from bday_te where date >= 20261120 and spec like '%dteNone%' group by all order by 1, 2", 60)
show(con, '以前的逐笔与 EOD：几只，2026-09 以后按月', "select sym, date // 100 ym, sum(nboth)::bigint n, sum(t_lt)::bigint lt, sum(tvol) / sum(evol) r from bday_te where date >= 20260901 and sym in ('NVDA', 'SPXW', 'SPY', 'AAPL', 'TSLA', 'IWM') and spec like '%dteNone%' group by all order by 1, 2", 60)
con.execute("create table t as select sym, date, exp, strike, cp, count(*) n, sum(size)::bigint vol from t0 group by all")
con.execute("create table d as select e.sym, e.date, e.exp, e.strike, e.cp, e.vol ev, e.cnt ec, coalesce(t.vol, 0) tv, coalesce(t.n, 0) tn from e left join t using (sym, date, exp, strike, cp) where e.sym in (select sym from t) and e.vol > 0")
show(con, '这几天量差按「少几笔」分', "select date, least(ec - tn, 6) short, count(*) n, sum(ev - tv)::bigint dv from d where ev <> tv group by all order by 1, 2", 80)
show(con, '这几天各标的的量差占比（最大的 12 只）', "select date, string_agg(sym || ':' || round(100 * r, 2) || '%', ' ' order by r desc)[1:300] from (select date, sym, 1 - sum(tv) / sum(ev) r from d group by all having sum(ev) > 2000 qualify row_number() over (partition by date order by r desc) <= 12) group by 1 order by 1")
show(con, '逐笔的成交条件代码：每天前 25 个', "select cond, " + ', '.join(f'count(*) filter (date = {x}) d{x % 10000}' for x in (20261218, 20261221, 20261222, 20261223, 20261224, 20261228)) + " from t0 group by 1 order by count(*) desc", 25)
# 2 逐笔断档
con.execute("create table tm as select sym, date, ms // 60000 m, count(*) n from t0 group by all")
con.execute("""create table gp as with s as (select sym, date from tm group by all having sum(n) >= 8000), a as (select sym, date, m, lag(m) over (partition by sym, date order by m) p from tm join s using (sym, date))
    select sym, date, p + 1 a, m - 1 b, m - p - 1 k from a where m - p > 3 and m <= case when date = 20261224 then 779 else 959 end""")
show(con, '逐笔活跃标的连续 3 分钟以上没有成交', "select date, a // 60 h, a % 60 mi, max(k) k, count(*) syms, string_agg(sym, ' ')[1:200] from gp group by 1, 2, 3 order by syms desc, 1, 2, 3", 40)
show(con, '每天全部核心标的每 30 分钟的成交笔数占比', "select date, " + ', '.join(f"round(100.0 * sum(n) filter (m // 30 = {k}) / sum(n), 1) h{k // 2}_{k % 2 * 3}0" for k in range(19, 33)) + " from tm group by 1 order by 1")
# 3 提前收盘日
HALF = '20231124, 20240703, 20241129, 20241224, 20250703, 20251128, 20251224, 20261127'
show(con, '往年提前收盘日与它前一个交易日：Greeks EOD 的 IV 异常', f"""with d as (select distinct date from bday_gk where sym = 'SPY'), h as (select date, (select max(x.date) from d x where x.date < d.date) p from d where date in ({HALF})), v as (select date, chk, sum(n) n from vday where kind = 'gk' and chk in ('iv0_otm', 'iv0_quoted', 'iv_hi') and spec like '%dte3650%' group by all), c as (select date, sum(n) n from bday_gk where spec like '%dte3650%' group by 1)
    select h.date, chk, sum(v.n) filter (v.date = h.date)::bigint n, sum(v.n) filter (v.date = h.p)::bigint prev, any_value(c.n)::bigint cds from h join v on v.date in (h.date, h.p) join c on c.date = h.date group by all order by 1, 2""", 60)
show(con, '往年提前收盘日：SPXW、XSP、LLY、DIA 的 iv0_otm', f"select date, string_agg(sym || ':' || n, ' ') from (select date, sym, max(n) n from vday where kind = 'gk' and chk = 'iv0_otm' and sym in ('SPXW', 'XSP', 'LLY', 'DIA') and (date in ({HALF}) or date between 20261116 and 20261217) group by all) group by 1 order by 1", 60)
show(con, '往年提前收盘日：1 分钟报价最长静止段', f"select date, count(distinct sym) syms, count(distinct sym) filter (frun >= 170) still, min(frun_start) filter (frun >= 170) / 3600000.0 a, max(frun_start) filter (frun >= 170) / 3600000.0 b, max(m1) / 3600000.0 m1 from bday_q where kind = 'quote_1m' and date in ({HALF}) group by 1 order by 1")
con.execute(f"create table z as select sym, date, {DTE} dte, cp, strike, s, iv, bid, ask, (bid + ask) / 2 m, greatest(case when cp = 'C' then s - strike else strike - s end, 0) itr from g where iv = 0 and bid > 0 and ask > bid and exp > date and s > 0")
show(con, 'IV 记成 0、但报价高于内在价值的：按到期天数和虚实', "select date, case when dte <= 7 then '0-7' when dte <= 45 then '8-45' when dte <= 365 then '46-365' else '366+' end b, count(*) n, count(*) filter (itr = 0) otm, count(*) filter (cp = 'C') calls, median(m - itr) over_med, median((m - itr) / s) over_rel, count(*) filter (cp = 'C' and m < s - strike * exp(-0.0418 * dte / 365.0)) below_fwd from z where m > itr * 1.01 + 0.05 group by all order by 1, 2", 40)
show(con, 'SPXW 同上', "select date, case when dte <= 7 then '0-7' when dte <= 45 then '8-45' when dte <= 365 then '46-365' else '366+' end b, count(*) n, count(*) filter (itr = 0) otm, count(*) filter (cp = 'C') calls, count(*) filter (cp = 'C' and m < s - strike * exp(-0.0418 * dte / 365.0)) below_fwd from z where sym = 'SPXW' and m > itr * 1.01 + 0.05 group by all order by 1, 2", 40)
show(con, 'IV 大于 5 的按到期天数', "select date, case when exp = date then '当天到期' when " + DTE + " <= 7 then '1-7' else '8+' end b, count(*) n from g where iv > 5 group by all order by 1, 2")
show(con, '指数的 Greeks 标的价与平价推算价（基点）', f"""with q as (select sym, date, exp, strike, cp, (bid + ask) / 2 m, (ask - bid) / 2 h from e where sym in ('SPXW', 'SPX', 'XSP', 'NDXP', 'RUTW', 'DIA', 'SPY', 'QQQ', 'LLY', 'OEX', 'META') and bid > 0 and ask > bid and {DTE} between 2 and 12),
    j as (select c.sym, c.date, c.exp, c.strike + c.m - p.m f, abs(c.m - p.m) a, c.h + p.h h from q c join q p using (sym, date, exp, strike) where c.cp = 'C' and p.cp = 'P'), k as (select sym, date, arg_min(f, a) f, arg_min(h, a) h from j group by all), s as (select sym, date, mode(s) s, max(ums) / 3600000.0 ums from g group by all)
    select date, string_agg(sym || ':' || round(10000 * (f / s - 1), 1) || '±' || round(10000 * h / s, 1) || '@' || round(ums, 2), ' ' order by sym) from k join s using (sym, date) group by 1 order by 1""")
# 4 OEX 等持仓量整只没变
show(con, 'OEX 历史上持仓量整只没变而前一天有成交的天数', "select sym, date // 10000 y, count(*) days, count(*) filter (nsame = n and nvol > 0) same, max(nvol) filter (nsame = n) mv from bday_doi where sym in ('OEX', 'XEO') and n >= 50 group by all order by 1, 2")
show(con, 'OEX 每天的成交和持仓', "select a.date, a.n, a.vol, a.nv, b.n on_, b.oi from (select date, count(*) n, sum(vol)::bigint vol, count(*) filter (vol > 0) nv from e where sym = 'OEX' group by 1) a left join (select date, count(*) n, sum(oi)::bigint oi from o where sym = 'OEX' group by 1) b using (date) order by 1")
show(con, '持仓量整只没变、前一天有成交的（12-18 以后，20 个合约以上）', """with x as (select distinct date from e), n as (select date, lead(date) over (order by date) nx from x), a as (select o.sym, n.nx, o.exp, o.strike, o.cp, o.oi, e.vol from o join n using (date) left join e using (sym, date, exp, strike, cp)),
    b as (select a.sym, a.nx date, count(*) n, count(*) filter (a.oi = p.oi) same, sum(a.vol)::bigint vol, count(*) filter (a.vol > 0) nv from a join o p on p.sym = a.sym and p.date = a.nx and p.exp = a.exp and p.strike = a.strike and p.cp = a.cp group by all) select date, count(*) syms, string_agg(sym || ':' || n || '合约/' || nv || '有量/' || vol, ' ' order by vol desc)[1:400] from b where n >= 20 and same = n and vol > 0 group by 1 order by 1""")
# 5 停更的标的
show(con, 'BLNK、IRDM 每天', "select sym, max(date) last, min(date) first, count(distinct date) d from bday_eod where sym in ('BLNK', 'IRDM') and date >= 20261101 group by 1")
show(con, 'BLNK、IRDM 新文件里', "select 'eod' k, sym, date, count(*) n, sum(vol)::bigint v from e where sym in ('BLNK', 'IRDM') group by all union all select 'oi', sym, date, count(*), sum(oi)::bigint from o where sym in ('BLNK', 'IRDM') group by all order by 1, 2, 3")
con.execute("create table pm as select sym, max(n) n from bday_eod where src = 'partial' and date between 20261201 and 20261217 group by 1")
show(con, '12 月前半有、这几天没有 EOD 的标的', f"select d.date, count(*) n, string_agg(p.sym, ' ' order by p.n desc)[1:300] from pm p cross join (select distinct date from e where date >= {D0}) d left join (select distinct sym, date from e) x on x.sym = p.sym and x.date = d.date where x.sym is null and p.sym in (select distinct regexp_extract(path, 'underlying=([^/]+)/', 1) from files where path like 'partial/2026-12/pool-eod/%' or path like 'partial/2026-12/eod/%' or path like 'partial/2026-12/long13%') group by 1 order by 1")
# 6 持仓量有、EOD 没有
show(con, '持仓量有、EOD 没有的（未到期）', "select o.date, count(*) n, count(distinct o.sym) syms, sum(oi)::bigint oi, string_agg(distinct o.sym, ' ')[1:200] eg from o anti join e using (sym, date, exp, strike, cp) where o.exp >= o.date group by 1 order by 1")
show(con, 'EOD 有成交、前一天就挂着、当天没有持仓量', "with f as (select sym, exp, strike, cp, min(date) f from e group by all) select e.date, count(*) n, count(distinct e.sym) syms, string_agg(distinct e.sym, ' ')[1:200] eg from e join f using (sym, exp, strike, cp) anti join o using (sym, date, exp, strike, cp) where e.vol > 0 and f.f < e.date and e.sym in (select sym from o) group by 1 order by 1")
# 7 倒挂集中在哪
q1 = rd('option_quote_1m', sys.argv[1], {'META'})
show(con, 'META 1 分钟倒挂在哪几分钟', f"select date::int date, ms_of_day / 3600000.0 h, count(*) n, count(distinct expiration) exps, max(bid - ask) mx from {q1} where bid > ask and ask > 0 group by 1, 2 order by 3 desc, 1, 2", 15)
show(con, 'EOD 里价格离谱、有量没笔数的位置', "select date, sym, exp, strike, cp, vol, cnt, vol > 0 v, greatest(open, high, low, close) > 20000 px, greatest(bid, ask) > 20000 qt from e where (vol > 0) <> (cnt > 0) or greatest(open, high, low, close, bid, ask) > 20000")
