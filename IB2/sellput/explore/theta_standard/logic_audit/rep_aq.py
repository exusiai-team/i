"""几十只标的同一天出现买价高于卖价：发生在哪几分钟。读原文件，只打印分钟与合约数。用法 rep_aq.py SYM.YYYYMMDD,…"""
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
    p = pick('option_quote_1m', s, ym)
    g = C.fetch([p], Path('dl'))[p][0]
    con.execute(f"create or replace temp table q as select date::int date, ms_of_day // 60000 m, bid, ask from read_parquet('{g}', hive_partitioning = false) where date in ({','.join(map(str, ds))}) and bid > 0 and ask > 0")
    show(con, f'{s} 买价高于卖价最多的分钟', "select date, string_agg(printf('%02d:%02d', (m // 60)::int, (m % 60)::int) || '=' || c, ' ' order by c desc)[1:260] mins, sum(c) total from (select date, m, count(*) filter (bid > ask) c from q group by 1, 2 having c >= 5) group by 1 order by 1")
    Path(g).unlink(missing_ok=True)
