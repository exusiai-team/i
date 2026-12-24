"""1 分钟报价里整天没有报价的合约：是看涨还是看跌、哪些到期日；同一天 EOD、1 秒、逐笔有没有。读原文件，只打印计数。用法 rep_aw.py SYM.YYYYMMDD,…"""
import sys
from collections import defaultdict
from pathlib import Path

import common as C
import sqlx
from report_util import show
from rep_s_util import pick

con = sqlx.connect()
by = defaultdict(list)
for it in sys.argv[1].split(','):
    s, d = it.split('.')
    by[(s, int(d) // 100)].append(int(d))
for (s, ym), ds in by.items():
    p = {'q': pick('option_quote_1m', s, ym), 'e': pick('option_eod', s, ym), 't': pick('option_trade_quote', s, ym), 'b': pick('option_quoteb_1s', s, ym)}
    p = {k: v for k, v in p.items() if v}
    g = C.fetch(list(p.values()), Path('dl'))
    dd = ','.join(map(str, ds))
    K = 'date::int date, expiration::int exp, strike, "right" r'
    for k, a in (('q', 'count(*) filter (ask > 0) v'), ('b', 'count(*) filter (ask > 0) v'), ('t', 'count(*) v')):
        if k in p:
            con.execute(f"create or replace temp table {k} as select {K}, {a} from read_parquet('{g[p[k]][0]}', hive_partitioning = false) where date in ({dd}) group by all")
        else:
            con.execute(f"create or replace temp table {k} (date int, exp int, strike double, r varchar, v bigint)")
    con.execute(f"create or replace temp table e as select {K}, bid, ask, volume from read_parquet('{g[p['e']][0]}', hive_partitioning = false) where date in ({dd})")
    show(con, f'{s} 1 分钟整天没有报价的合约', """select q.date, q.r, q.exp = q.date expiring, count(*) n, count(*) filter (q.v = 0) no_quote, count(*) filter (q.v = 0 and e.ask > 0) eod_quoted, count(*) filter (q.v = 0 and e.volume > 0) eod_traded, count(*) filter (q.v = 0 and t.v > 0) has_ticks,
        count(b.v) sec, count(*) filter (b.v = 0) sec_none, count(distinct q.exp) exps, count(distinct q.exp) filter (q.v = 0) exps_none from q left join e using (date, exp, strike, r) left join t using (date, exp, strike, r) left join b using (date, exp, strike, r) group by all order by 1, 2, 3""", 40)
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
