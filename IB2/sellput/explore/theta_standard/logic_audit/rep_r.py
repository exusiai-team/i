"""逐笔成交在一天里有没有断档：给定标的与月份，逐日看首末成交时刻、09:30–16:00 内最长的无成交间隔、总量。只读，只打印计数。用法 rep_r.py SYM.YYYYMM[.DD-DD],…"""
import sys
from pathlib import Path

import common as C
import sqlx

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, ym, *r = it.split('.')
    ym = int(ym)
    a, b = (int(x) for x in r[0].split('-')) if r else (1, 31)
    ps = []
    for p, *_ in C.listing(f'extra/option_trade_quote/underlying={s}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b']:
            ps.append(dict(q, path=p))
    if not ps:
        print('没有文件', it)
        continue
    p = max(ps, key=C.rank)['path']
    g = C.fetch([p], Path('dl'))
    for d, n, v, f, l, gap, at, late in con.execute(f"""with t as (select date, ms_of_day ms, size from read_parquet('{g[p][0]}', hive_partitioning = false) where date between {ym * 100 + a} and {ym * 100 + b}),
        x as (select date, ms, ms - lag(ms) over (partition by date order by ms) g from t where ms between 34200000 and 57600000)
        select t.date, count(*), sum(size), min(ms) / 3600000.0, max(ms) / 3600000.0, any_value(y.g) / 60000.0, any_value(y.m) / 3600000.0, sum(size) filter (ms >= 54000000) / sum(size) from t join (select date, max(g) g, arg_max(ms, g) m from x group by 1) y using (date) group by 1 order by 1""").fetchall():
        print(f'DAY {s} {d} 笔 {n} 量 {v} 首 {f:.2f} 末 {l:.2f} 最长间隔 {gap:.1f} 分钟 到 {at:.2f} 15 点后占 {late:.2f}', flush=True)
    Path(g[p][0]).unlink(missing_ok=True)
