"""到期日清单与实际合约对照；持仓量发布时刻晚于开盘的行是不是同一口径。只读，只打印分布与计数。"""
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()
rows = C.listing()
ps = []
for path, size, *_ in rows:
    p = C.parse(path)
    if p and p['ext'] == 'parquet':
        p.update(path=path, size=size)
        ps.append(p)
C.mark_covered(ps)
ref = {p.split('/')[-1].split('_')[0]: p for p, *_ in rows if p.startswith('extra/ref/expirations/') and p.endswith('.parquet')}
print('到期日清单文件', len(ref), list(ref.values())[:2])
DL = Path('dl')
con.execute('create table act (sym varchar, exp int, d0 int, d1 int, n bigint, nv bigint)')
con.execute('create table lateq (sym varchar, y int, late boolean, n bigint, nv bigint, same bigint, moved bigint, bad_same bigint, bad_next bigint)')
con.execute('create table latems (sym varchar, date int, ms int, n bigint)')
syms = sorted({p['sym'] for p in ps if p['kind'] == 'eod' and p['spec'].endswith('dte3650') and p['root'] == 'extra/'} & {p['sym'] for p in ps})
g0 = C.fetch(list(ref.values()), DL)
con.execute(f"create table xp as select symbol sym, replace(expiration::varchar, '-', '')::int exp from read_parquet({lst([v[0] for v in g0.values()])}, union_by_name = true, hive_partitioning = false)")
want = {r[0] for r in con.execute('select distinct sym from xp').fetchall()}
for i, s in enumerate(syms):
    e = [p for p in ps if p['sym'] == s and p['kind'] == 'eod' and not p.get('cover') and p['root'].startswith(('extra/', 'partial/'))]
    top = max(C.rank(p) for p in e if p['root'] == 'extra/')
    e = [p for p in e if p['root'] != 'extra/' or C.rank(p) == top]
    o = [p for p in ps if p['sym'] == s and p['kind'] == 'oi' and not p.get('cover') and p['root'] == 'extra/' and 2018 <= p['a'] // 100 <= 2022]
    if o:
        t2 = max(C.rank(p) for p in o)
        o = [p for p in o if C.rank(p) == t2]
    try:
        g = C.fetch([p['path'] for p in e + o], DL)
        ef = lst([g[p['path']][0] for p in e if p['path'] in g])
        con.execute(f"insert into act select '{s}', expiration::int, min(date), max(date), count(*), count(*) filter (volume > 0) from read_parquet({ef}, union_by_name = true, hive_partitioning = false) group by all")
        if o:
            of = lst([g[p['path']][0] for p in o if p['path'] in g])
            con.execute(f"create or replace temp table oo as select distinct date::int date, expiration::int exp, strike, \"right\" cp, ms_of_day ms, open_interest oi from read_parquet({of}, union_by_name = true, hive_partitioning = false)")
            con.execute(f"insert into latems select '{s}', date, ms // 60000 * 60000, count(*) from oo where ms >= 34200000 group by all")
            con.execute(f"""create or replace temp table oe as with dd as (select date, row_number() over (order by date) i from (select distinct date from oo)),
                a as (select oo.*, i, lag(oi) over w po, lag(i) over w pi, lead(oi) over w no_, lead(i) over w ni from oo join dd using (date) window w as (partition by exp, strike, cp order by i)),
                v as (select date::int date, expiration::int exp, strike, "right" cp, max(volume) v from read_parquet({ef}, union_by_name = true, hive_partitioning = false) group by all),
                b as (select a.*, v.v vol, (select 1) k, lag(v.v) over (partition by a.exp, a.strike, a.cp order by i) pv from a left join v using (date, exp, strike, cp))
                select * from b where pi = i - 1""")
            con.execute(f"""insert into lateq select '{s}', date // 10000, ms >= 34200000, count(*), count(*) filter (pv > 0), count(*) filter (pv > 0 and oi = po), count(*) filter (oi <> po), count(*) filter (oi > po and oi - po > coalesce(pv, 0)),
                count(*) filter (oi > po and oi - po > coalesce(vol, 0)) from oe group by all""")
    except Exception as ex:  # noqa: BLE001
        print('出错', s, type(ex).__name__, str(ex)[:300], flush=True)
    for v in (g or {}).values():
        Path(v[0]).unlink(missing_ok=True)
    if i % 10 == 0:
        print(i, s, flush=True)
show(con, '到期日清单里有、实际合约没有（2016 起、2026-12-18 前）', """select xp.sym, count(*) n, min(xp.exp), max(xp.exp), count(*) filter (isodow(d8(xp.exp)) >= 6) weekend, string_agg(xp.exp::varchar, ',' order by xp.exp)[1:120] from xp join (select sym, min(d0) a, max(d1) b from act group by 1) s using (sym) left join act using (sym, exp)
    where act.sym is null and xp.exp between s.a and s.b group by 1 order by 2 desc""", 80)
show(con, '实际合约有、到期日清单没有', """select act.sym, count(*) n, sum(act.n) nrows, sum(nv) nv, min(act.exp), max(act.exp), string_agg(act.exp::varchar || ':' || act.n, ',' order by act.exp)[1:160] from act join (select distinct sym from xp) s using (sym) left join xp using (sym, exp) where xp.sym is null group by 1 order by 2 desc""", 80)
show(con, '没有到期日清单的核心标的', "select string_agg(distinct sym, ',') from act where sym not in (select sym from xp)")
show(con, '只出现 1 天的到期日（不是当天到期新挂）', "select sym, exp, d0, d1, n, nv from act where d0 = d1 and exp <> d0 and d1 < 20261110 and n > 3 order by d0, sym", 120)
show(con, '最后有行日早于到期日 5 天以上（合约中途消失）', "select sym, count(*) n, min(exp), max(exp), string_agg(exp::varchar || '@' || d1, ',' order by exp)[1:200] from act where d8(exp) - d8(d1) > 5 and exp < 20261110 group by 1 order by 2 desc", 100)
show(con, '持仓量：开盘后才发布的行与正常行的口径对照', "select y, late, sum(n) n, sum(nv) nv, sum(same) / sum(nv) unchanged, sum(moved) / sum(n) moved, sum(bad_same) / sum(moved) bad_same, sum(bad_next) / sum(moved) bad_next, count(distinct sym) syms from lateq group by all order by 1, 2", 40)
show(con, '持仓量：开盘后发布的时刻分布', "select date // 100 ym, count(distinct date) d, count(distinct sym) syms, sum(n) n, mode(ms) / 3600000.0 h, min(ms) / 3600000.0, max(ms) / 3600000.0 from latems group by 1 order by 1", 80)
show(con, '持仓量：整天都在开盘后发布的日子', "select date, count(distinct sym) syms, sum(n) n, mode(ms) / 3600000.0 h from latems group by 1 order by 3 desc", 40)
