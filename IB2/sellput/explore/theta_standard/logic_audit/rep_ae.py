"""EOD 收盘报价和 16:15 的 1 分钟报价不同时，差在哪：买价、卖价各自相同的比例，价差变宽还是变窄。只读，只打印比例。用法 rep_ae.py SYM.YYYYMMDD,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from rep_s_util import pick
from report_util import show

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, d = it.split('.')
    d = int(d)
    ym = d // 100
    qs = [dict(C.parse(p), path=p) for p, *_ in C.listing(f'extra/option_quote_1m/underlying={s}/year={ym // 100}/') if C.parse(p) and C.parse(p)['ext'] == 'parquet' and C.parse(p)['a'] <= ym <= C.parse(p)['b'] and 'dte45' in p]
    q, e = max(qs, key=C.rank)['path'], pick('option_eod', s, ym)
    g = {k: v[0] for k, v in C.fetch([q, e], Path('dl')).items()}
    con.execute(f"create or replace temp table j as select q.*, e.bid eb, e.ask ea, e.v from (select expiration::int exp, strike, \"right\" cp, ms_of_day ms, bid, ask from read_parquet('{g[q]}', hive_partitioning = false) where date = {d} and ms_of_day in (57600000, 58200000, 58440000, 58500000)) q join (select expiration::int exp, strike, \"right\" cp, bid, ask, volume v from read_parquet('{g[e]}', hive_partitioning = false) where date = {d}) e using (exp, strike, cp)")
    show(con, it, 'select ms / 3600000.0 h, count(*) n, avg((bid = eb and ask = ea)::int) same, avg((bid = eb)::int) same_bid, avg((ask = ea)::int) same_ask, median(ask - bid) w1m, median(ea - eb) weod, avg((eb < bid)::int) bid_lower, avg((ea > ask)::int) ask_higher, avg((eb = 0)::int) eb0, avg((eb > ea and ea > 0)::int) crossed, median(abs((eb + ea) - (bid + ask)) / nullif(bid + ask, 0)) mid_diff from j group by 1 order by 1', 6)
    show(con, f'{it} 按到期日', "select exp, count(*) n, avg((bid = eb and ask = ea)::int) same from j where ms = 58500000 group by 1 order by 1", 9)
    for v in g.values():
        Path(v).unlink(missing_ok=True)
