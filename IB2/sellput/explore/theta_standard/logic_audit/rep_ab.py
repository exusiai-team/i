"""EOD 记成零成交的合约，当天逐笔成交的条件代码组合；只看 EOD 有这一行的合约。只读，只打印计数。用法 rep_ab.py SYM.YYYYMM,…"""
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
    con.execute(f"create or replace temp table j as select t.*, e.v ev from (select date, expiration::int exp, strike, \"right\" cp, sum(size) v, count(*) c, count(distinct condition) nk, list_sort(list(distinct condition))::varchar ks, bool_and(condition in (95, 106)) o from read_parquet('{g[t]}', hive_partitioning = false) {w} group by all) t join (select date, expiration::int exp, strike, \"right\" cp, max(volume) v from read_parquet('{g[e]}', hive_partitioning = false) {w} group by all) e using (date, exp, strike, cp)")
    show(con, f'{it} 有 EOD 行的合约', 'select count(*) n, count(*) filter (ev = 0) lost, count(*) filter (o) only_95_106, count(*) filter (o and ev = 0) lost_of_those, count(*) filter (not o and ev = 0) lost_other, sum(v) filter (ev = 0) vol, sum(v) tot from j')
    show(con, f'{it} 记成 0 的合约的条件组合', "select ks, count(*) n, count(*) filter (ev = 0) lost from j group by 1 having lost > 0 order by 3 desc limit 8", 8)
    for v in g.values():
        Path(v).unlink(missing_ok=True)
