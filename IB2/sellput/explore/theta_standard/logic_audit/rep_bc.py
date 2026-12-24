"""今天另存的补数文件逐个打开查：rebuilt/option_quote_1m、refetched/、remapped/ 里盘中的。每个合约·日：行数、有没有重复分钟、整天为 0、买价高于卖价。只打印计数。"""
import re
from pathlib import Path

import common as C
import sqlx
from report_util import show

con = sqlx.connect()
ls = [r for p in ('rebuilt/option_quote_1m/', 'refetched/', 'remapped/option_quote_1m/', 'remapped/option_trade_quote/') for r in C.listing(p) if r[0].endswith('.parquet')]
print('文件', len(ls), f'{sum(r[1] for r in ls) / 1e6:.0f} MB')
for r in ls:
    C.KNOWN[r[0]] = (r[1], r[2])
ps = [r[0] for r in ls]
bad = []
for i in range(0, len(ps), 200):
    g = C.fetch(ps[i:i + 200], Path('dl'))
    bad += [p for p in ps[i:i + 200] if p not in g]
print('没拿到', len(bad))


def grp(p):
    a = p.split('/')
    return 'RUT类归零日' if 'zerofix' in p else a[0] + ' ' + a[1]


con.execute('create table r (g varchar, sym varchar, date int, cds bigint, nrows bigint, dup bigint, zero bigint, cross_rows bigint, mn int, mx int, m0 int, m1 int)')
con.execute('create table t (g varchar, sym varchar, date int, cds bigint, nrows bigint, vol bigint, dup bigint)')
for p in ps:
    f, sym = f'dl/{p}', re.search(r'underlying=([^/]+)', p).group(1)
    if not Path(f).exists():
        continue
    cols = [c[0] for c in con.execute(f"describe select * from read_parquet('{f}', hive_partitioning = false)").fetchall()]
    if 'size' in cols:
        con.execute(f"insert into t select '{grp(p)}', '{sym}', date::int, count(distinct (expiration, strike, \"right\")), count(*), sum(size), count(*) - count(distinct columns(*)) from (select date, expiration, strike, \"right\", ms_of_day, size from read_parquet('{f}', hive_partitioning = false)) group by date" if False else
                    f"insert into t select '{grp(p)}', '{sym}', date::int, count(distinct (expiration, strike, \"right\")), count(*), sum(size), 0 from read_parquet('{f}', hive_partitioning = false) group by date")
    elif 'ms_of_day' in cols and 'ask' in cols and 'volume' not in cols:
        con.execute(f"""insert into r with c as (select date::int d, expiration, strike, "right" x, count(*) n, count(*) - count(distinct ms_of_day) dup, count(*) filter (ask > 0) v, count(*) filter (bid > ask and ask > 0) cr, min(ms_of_day) a, max(ms_of_day) b from read_parquet('{f}', hive_partitioning = false) group by all)
            select '{grp(p)}', '{sym}', d, count(*), sum(n), sum(dup), count(*) filter (v = 0), sum(cr), min(n), max(n), min(a) // 60000, max(b) // 60000 from c group by d""")
    else:
        print('其他格式', p.rsplit('/', 1)[-1], cols[:12])
show(con, '1 分钟报价：每组合计', "select g, count(distinct (sym, date)) sd, sum(cds) cds, sum(nrows) nrows, sum(dup) dup, sum(zero) zero, sum(cross_rows) crossed, min(mn) mn, max(mx) mx, min(m0) m0, max(m1) m1 from r group by 1 order by 1")
show(con, 'RUT 类与 ARKK、调整日：逐个', "select g, sym, date, sum(cds) cds, sum(zero) zero, sum(cross_rows) crossed, min(mn) mn, max(mx) mx, min(m0) m0 from r where g not like 'rebuilt%' group by all order by 1, 3, 2", 60)
show(con, '仍整天为 0 的（rebuilt）', "select sym, date, sum(cds) cds, sum(zero) zero from r where g like 'rebuilt%' group by all having sum(zero) > 0 order by 2", 40)
show(con, '逐笔：调整日', "select sym, date, sum(cds) cds, sum(nrows) n, sum(vol)::bigint vol from t group by all order by 2, 1", 60)
