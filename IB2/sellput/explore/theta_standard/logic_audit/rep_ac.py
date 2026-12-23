"""逐笔成交里完全相同的行（同一合约、同一毫秒、同一序号、同价同量）占多少量，EOD 成交量和笔数是否把它们算进去了。只读，只打印计数。用法 rep_ac.py SYM.YYYYMM,…"""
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
    cols = [r[0] for r in con.execute(f"describe select * from read_parquet('{g[t]}', hive_partitioning = false)").fetchall()]
    ex = ', exchange' if 'exchange' in cols else ''
    con.execute(f"create or replace temp table r as select date, expiration::int exp, strike, \"right\" cp, ms_of_day ms, sequence sq, price, size, condition k{ex}, count(*) c from read_parquet('{g[t]}', hive_partitioning = false) {w} group by all")
    show(con, f'{it} 重复概况', "select sum(c) nrows, sum(c - 1) dup, sum(c - 1) / sum(c) r, sum(size * (c - 1)) dv, sum(size * c) v, sum(size * (c - 1)) / sum(size * c) vr, max(c) mx, count(distinct date) filter (c > 1) d, count(*) filter (c > 1 and sq = 0) sq0 from r")
    show(con, f'{it} 重复行的条件代码', "select k, count(*) n, sum(c - 1) dup, sum(c - 1) / sum(c) r from r group by 1 having sum(c - 1) > 0 order by 3 desc limit 8", 8)
    con.execute(f"create or replace temp table j as select a.*, e.v ev, e.c ec from (select date, exp, strike, cp, sum(c) n, count(*) nd, sum(size * c) v, sum(size) vd from r group by all) a join (select date, expiration::int exp, strike, \"right\" cp, max(volume) v, max(\"count\") c from read_parquet('{g[e]}', hive_partitioning = false) {w} group by all) e using (date, exp, strike, cp)")
    show(con, f'{it} 有重复的合约·日：EOD 和哪个相等', "select count(*) n, count(*) filter (ev = v) eq_with_dup, count(*) filter (ev = vd) eq_dedup, count(*) filter (ec = n) cnt_with_dup, count(*) filter (ec = nd) cnt_dedup from j where n > nd and v > vd")
    for v in g.values():
        Path(v).unlink(missing_ok=True)
