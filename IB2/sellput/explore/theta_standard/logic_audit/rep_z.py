"""EOD 成交量为 0、逐笔却有成交的合约：是哪一种成交。按当天笔数、成交时刻、条件代码、所在到期日分组对比。只读，只打印计数。用法 rep_z.py SYM.YYYYMM,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from rep_s_util import pick
from report_util import show

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, ym = it.split('.')
    ym = int(ym)
    e, t = pick('option_eod', s, ym), pick('option_trade_quote', s, ym)
    g = {k: v[0] for k, v in C.fetch([e, t], Path('dl')).items()}
    w = f'where date // 100 = {ym}'
    con.execute(f"create or replace temp table e as select date, expiration::int exp, strike, \"right\" cp, max(volume) v, max(\"count\") c, max(high) hi, max(bid) b, max(ask) a from read_parquet('{g[e]}', hive_partitioning = false) {w} group by all")
    con.execute(f"create or replace temp table t as select date, expiration::int exp, strike, \"right\" cp, sum(size) v, count(*) c, min(ms_of_day) f, max(ms_of_day) l, mode(condition) k from read_parquet('{g[t]}', hive_partitioning = false) {w} group by all")
    con.execute('create or replace temp table j as select t.*, coalesce(e.v, 0) ev, e.v is null noe, coalesce(e.c, 0) ec, e.hi, e.b, e.a from t left join e using (date, exp, strike, cp)')
    show(con, f'{it} 概况', 'select count(*) n, count(*) filter (ev = 0) lost, count(*) filter (ev = 0 and noe) no_row, count(*) filter (ev = 0 and hi > 0) hi_pos, count(*) filter (ev = 0 and b = 0 and a = 0) noquote, sum(v) filter (ev = 0) vol, median(v) filter (ev = 0) medv, count(distinct date) filter (ev = 0) d from j')
    show(con, f'{it} 按当天笔数', "select case when c >= 5 then 5 else c end cnt, count(*) n, count(*) filter (ev = 0) lost, count(*) filter (ev = 0) / count(*) r from j group by 1 order by 1")
    show(con, f'{it} 按最后成交时刻', "select l // 3600000 h, count(*) filter (c = 1) n1, count(*) filter (c = 1 and ev = 0) lost1, count(*) filter (ev = 0) lost from j group by 1 order by 1", 12)
    show(con, f'{it} 按条件代码（只看一笔的）', "select k, count(*) n, count(*) filter (ev = 0) lost from j where c = 1 group by 1 order by 2 desc limit 12", 12)
    show(con, f'{it} 按日', "select string_agg(date % 100 || ':' || l || '/' || n, ' ' order by date) x from (select date, count(*) n, count(*) filter (ev = 0) l from j group by 1)")
    for v in g.values():
        Path(v).unlink(missing_ok=True)
