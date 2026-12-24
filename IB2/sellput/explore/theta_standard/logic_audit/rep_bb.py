"""2022-02-22 上午：1 分钟报价从哪一分钟开始有值。读原文件，只打印每分钟有报价的合约数。"""
from pathlib import Path

import sqlx
from report_util import show
from rep_s_util import grab

con = sqlx.connect()
for s in ('SPX', 'SPXW', 'VIX'):
    g = grab({'q': ('option_quote_1m', s, 202202)}, 'dl')
    con.execute(f"create or replace temp table q as select ms_of_day // 60000 m, count(*) n, count(*) filter (ask > 0) k from read_parquet('{g['q']}', hive_partitioning = false) where date = 20220222 group by 1")
    show(con, f'{s} 2022-02-22 有报价的合约数，按分钟', "select printf('%02d:%02d', (m // 60)::int, (m % 60)::int) hhmm, n, k from q where m = 570 or m between 675 and 705 order by m", 60)
    show(con, f'{s} 有报价的合约不到一成的分钟', "select printf('%02d:%02d', (min(m) // 60)::int, (min(m) % 60)::int) a, printf('%02d:%02d', (max(m) // 60)::int, (max(m) % 60)::int) b, count(*) mins from q where k < 0.1 * n")
    for v in g.values():
        Path(v).unlink(missing_ok=True)
