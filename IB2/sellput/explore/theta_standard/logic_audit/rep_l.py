"""EOD 收盘报价到底取自哪一分钟：对给定的标的·日，逐分钟数有多少合约的 bid/ask 与 EOD 相同。只读，只打印比例。用法 rep_l.py SYM:YYYYMMDD,SYM:YYYYMMDD"""
import sys
from pathlib import Path

import common as C
import sqlx
from sqlx import lst

con = sqlx.connect()


def files(ds, sym, ym, pick):
    ps = []
    for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and pick in p:
            ps.append(dict(q, path=p))
    return [max(ps, key=C.rank)['path']] if ps else []


for it in sys.argv[1].split(','):
    s, d, *o = it.split('.')
    d = int(d)
    o = int(o[0]) if o else d        # 第三段：拿另一天的 1 分钟报价来对（查 EOD 是不是写成了别的日子的）
    e, q = files('option_eod', s, d // 100, 'dte3650') or files('option_eod', s, d // 100, 'dte120'), files('option_quote_1m', s, o // 100, 'dte45')
    if not e or not q:
        print('没有文件', it, e, q)
        continue
    g = C.fetch(e + q, Path('dl'))
    con.execute(f"create or replace temp table e as select expiration::int exp, strike, \"right\" cp, bid, ask from read_parquet('{g[e[0]][0]}', hive_partitioning = false) where date = {d}")
    con.execute(f"create or replace temp table q as select expiration::int exp, strike, \"right\" cp, ms_of_day ms, bid, ask from read_parquet('{g[q[0]][0]}', hive_partitioning = false) where date = {o}")
    n = con.execute('select count(*) from (select distinct exp, strike, cp from q) join e using (exp, strike, cp)').fetchone()[0]
    r = con.execute('select ms, count(*) filter (q.bid = e.bid and q.ask = e.ask) k, count(*) filter (q.bid <= e.bid + 1e-9 and q.ask >= e.ask - 1e-9) w from q join e using (exp, strike, cp) group by 1 order by k desc limit 6').fetchall()
    z = con.execute('select count(*) filter (ask = 0), count(*) filter (bid = ask), avg(ask - bid) from e join (select distinct exp, strike, cp from q) using (exp, strike, cp)').fetchone()
    c = con.execute('select max(ms) from q').fetchone()[0]
    print(it, '合约', n, '最像的分钟', [(f'{m // 3600000:02d}:{m // 60000 % 60:02d}', round(k / n, 3)) for m, k, w in r], 'EOD 0 报价', z[0], '锁定', z[1], '最后一分钟', c / 3600000, flush=True)
    Path(g[q[0]][0]).unlink(missing_ok=True)
