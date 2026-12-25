"""2016-10-10 核心标的：成交汇总里有、dte120 文件里没有的合约，是不是都在 dte3650 文件里。只打印计数。"""
from pathlib import Path

import duckdb

import common as C

con = duckdb.connect()
P = [p for p in Path(__file__).with_name('b5_files.csv').read_text().split() if p.endswith('_20161010.parquet')]
g = C.fetch_path(P, Path('dl'))
n = m = 0
for p, v in g.items():
    s = p.split('underlying=')[1].split('/')[0]
    fs = [r[0] for r in C.listing(f'extra/option_eod/underlying={s}/year=2016/') if (q := C.parse(r[0])) and q['ext'] == 'parquet' and q['a'] <= 201610 <= q['b']]
    o = [x[0] for x in C.fetch_path(fs, Path('dl')).values()]
    a, b = con.execute(f"""with o as (select distinct expiration, strike, "right" from read_parquet({o}, union_by_name = true, hive_partitioning = false) where date::int = 20161010)
        select count(*), count(o.strike) from read_parquet('{v[0]}', hive_partitioning = false) t left join o using (expiration, strike, "right")""").fetchone()
    n, m = n + a, m + b
    if b < a:
        print('缺', s, a, b)
print('标的', len(g), '合约', n, '对上', m)
