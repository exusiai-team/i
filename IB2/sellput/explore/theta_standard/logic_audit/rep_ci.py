"""SPX、SPXW、VIX 2020-08 到 2021-12 官方 Greeks EOD 每天有多少合约收盘买卖价是 0、有多少算得出 IV。只打印计数。"""
from pathlib import Path

import duckdb

import common as C
import rep_s_util as U

con = duckdb.connect()
W = [(s, y * 100 + m) for s in ('SPX', 'SPXW', 'VIX') for y, a in ((2020, 8), (2021, 1)) for m in range(a, 13)]
F = {k: U.cands('option_greeks_eod', *k)[:1] for k in W}
g = C.fetch_path(sorted({p for v in F.values() for p in v}), Path('dl'))
for (s, m), v in F.items():
    if not v or v[0] not in g:
        print('没有文件', s, m)
        continue
    for r in con.execute(f"""select date::int, count(*), count(*) filter (bid = 0 and ask = 0), count(*) filter (implied_volatility > 0), max(underlying_price) from read_parquet('{g[v[0]][0]}', hive_partitioning = false)
            where date::int // 100 = {m} group by 1 order by 1""").fetchall():
        print('ZG', s, *r, sep='\t')
