"""持仓量：开盘后才发布的行是不是新挂合约、值是不是 0；2019-10-10 是不是重发前一天。只读，只打印计数。"""
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()
S = ['SPY', 'QQQ', 'IWM', 'SPXW', 'AAPL', 'TSLA', 'NVDA', 'AMZN', 'GLD', 'XLF']


def files(ds, sym, spec, y0, y1):
    ps = []
    for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and spec in p and y0 <= q['a'] // 100 <= y1:
            ps.append(dict(q, path=p))
    C.mark_covered(ps)
    return [p['path'] for p in ps if not p.get('cover')]


con.execute('create table lt (sym varchar, y int, late boolean, n bigint, zero bigint, firsto bigint, eod_same bigint, eod_before bigint, eod_after bigint, eod_none bigint)')
con.execute('create table cmp (sym varchar, date int, n bigint, joined bigint, same bigint, pv bigint, pv_same bigint, same_next bigint)')
for s in S:
    a, b = files('option_oi', s, 'oi_dte3650', 2018, 2022), files('option_eod', s, 'eod_dte3650', 2018, 2022)
    g = C.fetch(a + b, Path('dl'))
    con.execute(f"create or replace temp table o as select distinct date::int date, expiration::int exp, strike, \"right\" cp, ms_of_day ms, open_interest oi from read_parquet({lst([g[p][0] for p in a])}, union_by_name = true, hive_partitioning = false)")
    con.execute(f"create or replace temp table e as select date::int date, expiration::int exp, strike, \"right\" cp, max(volume) v from read_parquet({lst([g[p][0] for p in b])}, union_by_name = true, hive_partitioning = false) group by all")
    con.execute("create or replace temp table fo as select exp, strike, cp, min(date) f from o group by all; create or replace temp table fe as select exp, strike, cp, min(date) f from e group by all")
    con.execute(f"insert into lt select '{s}', o.date // 10000, ms >= 34200000, count(*), count(*) filter (oi = 0), count(*) filter (fo.f = o.date), count(*) filter (fe.f = o.date), count(*) filter (fe.f < o.date), count(*) filter (fe.f > o.date), count(*) filter (fe.f is null) from o left join fo using (exp, strike, cp) left join fe using (exp, strike, cp) where o.date <> 20191010 and not (o.date // 10000 = 2022 and o.date > 20221115) group by all")
    con.execute("create or replace temp table dd as select date, row_number() over (order by date) i from (select distinct date from o)")
    con.execute(f"""insert into cmp with w as (select i from dd where date = 20191010), x as (select o.*, i from o join dd using (date) where i between (select i - 4 from w) and (select i + 4 from w))
        select '{s}', a.date, count(*), count(p.oi), count(*) filter (p.oi = a.oi), count(*) filter (p.oi is not null and v.v > 0), count(*) filter (p.oi = a.oi and v.v > 0), count(*) filter (q.oi = a.oi) from x a left join x p on p.i = a.i - 1 and p.exp = a.exp and p.strike = a.strike and p.cp = a.cp
        left join x q on q.i = a.i + 1 and q.exp = a.exp and q.strike = a.strike and q.cp = a.cp left join (select e.*, i from e join dd using (date)) v on v.i = a.i - 1 and v.exp = a.exp and v.strike = a.strike and v.cp = a.cp group by a.date""")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
show(con, '开盘后发布与正常发布：值为 0、首次出现、该合约日线首日早晚', "select y, late, sum(n) n, sum(zero) / sum(n) zero, sum(firsto) / sum(n) first_oi, sum(eod_same) / sum(n) eod_same, sum(eod_before) / sum(n) eod_before, sum(eod_after) / sum(n) eod_after, sum(eod_none) / sum(n) eod_none from lt group by all order by 1, 2")
show(con, '2019-10-10 前后：与前一日相同的合约占比', "select date, sum(n) n, sum(same) / sum(joined) same, sum(pv_same) / sum(pv) traded_same, sum(same_next) / sum(n) same_next from cmp group by 1 order by 1")
