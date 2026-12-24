"""几处单点：某标的某天的 1 分钟报价是真有值不动、还是全天是 0；逐笔和 EOD 那天有没有。读原文件，只打印计数。用法 rep_at.py SYM.YYYYMMDD,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from report_util import show
from rep_s_util import pick

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, d = it.split('.')
    d = int(d)
    ps = {k: pick(ds, s, d // 100) for k, ds in (('q', 'option_quote_1m'), ('t', 'option_trade_quote'), ('e', 'option_eod'))}
    g = C.fetch([p for p in ps.values() if p], Path('dl'))
    R = lambda k: f"read_parquet('{g[ps[k]][0]}', hive_partitioning = false)"   # noqa: E731
    if ps['q']:
        show(con, f'{it} 1 分钟（前后几天）', f"with a as (select date, expiration, strike, \"right\", count(*) n, count(*) filter (ask > 0) v, count(distinct hash(bid, ask)) k from {R('q')} where date between {d - 4} and {d + 4} group by all) select date, count(*) cds, sum(n) nrows, count(*) filter (v = 0) all_zero, count(*) filter (k = 1) one_value, count(*) filter (k <= 2) two_value, median(k) med_values from a group by 1 order by 1")
    if ps['t']:
        show(con, f'{it} 逐笔', f"select date, count(*) n, sum(size)::bigint vol, min(ms_of_day) / 3600000.0 a, max(ms_of_day) / 3600000.0 b from {R('t')} where date between {d - 4} and {d + 4} group by 1 order by 1")
    if ps['e']:
        show(con, f'{it} EOD', f"select date, count(*) n, sum(volume)::bigint vol, count(*) filter (ask > 0) quoted, max(last_trade_ms_of_day) / 3600000.0 lt from {R('e')} where date between {d - 4} and {d + 4} group by 1 order by 1")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
p = 'extra/option_quote_1m/underlying=ARKK/year=2018/month=03/ARKK_quote_1m_0930-1600_dte10_201803.parquet'
g = C.fetch([p], Path('dl'))
show(con, 'ARKK 2018-03 那个没有记录的文件', f"select count(*) n, min(date), max(date), count(distinct (date, expiration, strike, \"right\")) cds from read_parquet('{g[p][0]}', hive_partitioning = false)")
