"""分钟 Greeks 里 IV = 0 的行是不是只有解不出 IV 的价内合约；标的价为 0 的是哪几分钟。读原文件，只打印计数。用法 rep_ap.py SYM.YYYYMM,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from report_util import show
from rep_s_util import pick

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, ym = it.split('.')
    p = pick('option_greeks1_1m', s, int(ym))
    g = C.fetch([p], Path('dl'))[p][0]
    con.execute(f"""create or replace temp table g as select date::int date, ms_of_day ms, strike, "right" cp, expiration::int exp, bid, ask, implied_volatility iv, delta, underlying_price s from read_parquet('{g}', hive_partitioning = false)""")
    show(con, f'{it} 总数', "select count(*) n, count(*) filter (iv = 0) iv0, count(*) filter (iv = 0 and bid > 0 and ask > 0) iv0q, count(*) filter (s <= 0) s0, count(*) filter (iv = 0 and bid > 0 and s <= 0) iv0_s0 from g")
    show(con, f'{it} 标的价为 0 的分钟', "select ms / 60000 - 570 m, count(*) n, count(distinct date) d, min(date), max(date) from g where s <= 0 group by 1 order by 2 desc", 12)
    show(con, f'{it} IV=0 有报价、标的价正常：按内在价值与中间价', """select cp, case when i <= 0 then '价外' when i / s < 0.01 then '价内 0-1%' when i / s < 0.05 then '价内 1-5%' else '价内 5% 以上' end k, count(*) n, count(*) filter (iv = 0) iv0, count(*) filter (iv = 0 and (bid + ask) / 2 > i + 0.05) iv0_tv, median((bid + ask) / 2 - i) filter (iv = 0) tv_med
        from (select *, case when cp = 'C' then s - strike else strike - s end i from g where bid > 0 and ask > 0 and s > 0) group by 1, 2 order by 1, 2""")
    Path(g).unlink(missing_ok=True)
