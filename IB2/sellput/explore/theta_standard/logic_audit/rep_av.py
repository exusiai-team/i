"""逐笔合计明显少于 EOD 的日子：少的是哪个时段、哪些合约。读原文件，只打印计数。用法 rep_av.py SYM.YYYYMMDD,…"""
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
    ps = [pick('option_trade_quote', s, d // 100), pick('option_eod', s, d // 100)]
    g = C.fetch(ps, Path('dl'))
    t, e = (f"read_parquet('{g[p][0]}', hive_partitioning = false)" for p in ps)
    con.execute(f"create or replace temp table t as select date, expiration, strike, \"right\" r, ms_of_day ms, size from {t} where date between {d - 1} and {d + 2}")
    con.execute(f"create or replace temp table e as select date, expiration, strike, \"right\" r, volume v, \"count\" c, last_trade_ms_of_day lt from {e} where date = {d}")
    show(con, f'{it} 每半小时成交笔数、张数（当天和后一两天）', "select printf('%02d:%02d', (ms // 1800000 // 2)::int, (ms // 1800000 % 2 * 30)::int) hh, " + ', '.join(f"count(*) filter (date = {x}) n{x}, sum(size) filter (date = {x})::bigint v{x}" for x in (d, d + 1, d + 2)) + " from t group by 1 order by 1", 20)
    show(con, f'{it} EOD 与逐笔', f"""with a as (select expiration, strike, r, sum(size) tv, count(*) tc, max(ms) tl from t where date = {d} group by all) select count(*) n, sum(v)::bigint ev, sum(tv)::bigint tv, count(*) filter (v > nz(tv)) less, count(*) filter (v > 0 and tv is null) none, sum(v) filter (tv is null)::bigint none_v,
        count(*) filter (v > nz(tv) and tv > 0 and lt = tl) less_same_last, count(*) filter (lt < 34200000 and v > 0) only_night, median(lt) filter (tv is null and v > 0) / 3600000.0 none_lt from e left join a using (expiration, strike, r)""")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
