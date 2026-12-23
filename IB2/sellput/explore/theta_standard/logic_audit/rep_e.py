"""几处疑点打开原文件看分布：指数期权里的假合约行、休市日行、Greeks 期限不符、IV 为 0、EOD 创建时刻、持仓量重复与发布时刻。只读，只打印分布。"""
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()


def get(ds, sym, years, spec):
    ps = []
    for y in years:
        ps += [p for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={y}/') if p.endswith('.parquet') and spec in p]
    g = C.fetch(ps, Path('dl'))
    return f"read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false)"


def rd(name, ds, sym, years, spec):
    con.execute(f'create or replace view {name} as select * from {get(ds, sym, years, spec)}')


rd('vix', 'option_eod', 'VIX', range(2022, 2027), 'eod_dte3650')
show(con, 'VIX 到期日早于交易日或行权价/报价离谱的行', "select date, expiration, strike, \"right\", volume, count, bid > 1000 b_hi, ask > 1000 a_hi, close > 1000 c_hi, created_ms_of_day / 3600000.0 cr from vix where expiration < date or strike > 1000 or greatest(bid, ask, close) > 1000 order by 1, 2, 3 limit 80", 80)
show(con, 'VIX 周一至周五休市日（SPY 没有数据）的行', "select date, count(*) n, count(*) filter (volume > 0) nv, sum(volume) v, count(*) filter (ask > 0) q, min(created_ms_of_day) / 3600000.0, max(created_ms_of_day) / 3600000.0, max(last_trade_ms_of_day) / 3600000.0 from vix where date in (20220117, 20220221, 20220530, 20220620, 20220704, 20220905, 20221124, 20221226, 20230102, 20230116, 20230220, 20230407, 20230529, 20230619, 20230704, 20230904, 20231123, 20231225, 20240101, 20240115, 20240219, 20240329, 20240527, 20240619, 20240704, 20240902, 20241128, 20241225, 20250101, 20250109, 20250120, 20250217, 20250418, 20250526, 20250619, 20250704, 20250901, 20251127, 20251225, 20260101, 20260119, 20260216, 20260403, 20260525, 20260619, 20260703, 20260907, 20261126) group by 1 order by 1", 60)
rd('sw', 'option_eod', 'SPXW', [2024], 'eod_dte3650')
con.execute("create or replace temp table s1 as select date, expiration exp, strike, \"right\" cp, bid, ask, close, volume, count, created_ms_of_day cr from sw where date between 20240705 and 20240711")
show(con, 'SPXW 2024-07-09：与前后两天同合约报价差 3 倍以上', "select a.date, count(*) n, count(*) filter (a.bid > 3 * greatest(p.ask, q.ask) + 5) hi, count(*) filter (a.ask * 3 + 5 < least(p.bid, q.bid)) lo from s1 a join s1 p on p.date = (select max(date) from s1 where date < a.date) and p.exp = a.exp and p.strike = a.strike and p.cp = a.cp join s1 q on q.date = (select min(date) from s1 where date > a.date) and q.exp = a.exp and q.strike = a.strike and q.cp = a.cp group by 1 order by 1")
show(con, 'SPXW 2024-07-09 异常合约的行权价形态', "select date, count(*) n, count(*) filter (strike <> round(strike / 5) * 5) not5, count(*) filter (strike < 200) small, count(distinct strike) ks, min(strike), max(strike), min(cr) / 3600000.0, max(cr) / 3600000.0 from s1 group by 1 order by 1")
show(con, 'SPXW 2024-07-09 只有这一天才有的合约', "select count(*) n, count(*) filter (volume > 0) nv, min(strike), max(strike), count(distinct exp) e, count(*) filter (bid > 1000) hi from s1 a where date = 20240709 and not exists (select 1 from s1 b where b.date <> 20240709 and b.exp = a.exp and b.strike = a.strike and b.cp = a.cp)")
for sym, years in (('SPXW', [2024]), ('AAPL', [2016, 2022]), ('QQQ', [2023])):
    rd('gk', 'option_greeks_eod', sym, years, 'greekseod_dte3650')
    show(con, f'{sym} {years} IV=0 且有报价：价内、无时间价值、价外', """with a as (select *, case when "right" = 'C' then underlying_price - strike else strike - underlying_price end itm, (bid + ask) / 2 m from gk where bid > 0 and ask > 0 and expiration > date and underlying_price > 0)
        select count(*) n, count(*) filter (implied_volatility = 0) iv0, count(*) filter (implied_volatility = 0 and itm > 0 and m <= itm + 0.01) no_tv, count(*) filter (implied_volatility = 0 and itm > 0 and m > itm + 0.01) itm_tv, count(*) filter (implied_volatility = 0 and itm <= 0) otm, count(*) filter (implied_volatility = 0 and delta = 0) d0, count(*) filter (implied_volatility = 0 and abs(delta) = 1) d1 from a""")
    show(con, f'{sym} {years} IV=0 且价外：分布', """select date // 100 ym, count(*) n, median(bid) b, median(ask - bid) sp, median(expiration - date) dd, count(distinct expiration) e, median(iv_error) er from gk where bid > 0 and ask > 0 and expiration > date and underlying_price > 0 and implied_volatility = 0 and case when "right" = 'C' then underlying_price - strike else strike - underlying_price end <= 0 group by 1 order by 1""", 30)
    show(con, f'{sym} {years} (d1-d2)/IV 反推天数与到期天数不符', """with a as (select date, expiration, d8(expiration) - d8(date) dte, implied_volatility iv, pow((d1 - d2) / implied_volatility, 2) * 365 t, iv_error from gk where implied_volatility > 0 and expiration > date)
        select dte, count(*) n, count(*) filter (abs(t - dte) > greatest(2, 0.03 * dte)) bad, median(t) filter (abs(t - dte) > greatest(2, 0.03 * dte)) med_t, median(iv) filter (abs(t - dte) > greatest(2, 0.03 * dte)) med_iv, count(distinct date) filter (abs(t - dte) > greatest(2, 0.03 * dte)) d from a group by 1 having bad > 0 order by 3 desc""", 20)
rd('q19', 'option_eod', 'QQQ', [2019], 'eod_dte3650')
rd('sx', 'option_eod', 'SPXW', [2016, 2019, 2023], 'eod_dte3650')
for v in ('q19', 'sx', 'vix'):
    show(con, f'{v} EOD 创建时刻早于 13:00 的行', f"select date, count(*) n, count(*) filter (created_ms_of_day < 46800000) early, min(created_ms_of_day) / 3600000.0 a, median(created_ms_of_day) / 3600000.0 m, count(*) filter (created_ms_of_day < 46800000 and volume > 0) ev, count(*) filter (created_ms_of_day < 46800000 and ask > 0) eq from {v} group by 1 having early > 0 order by 3 desc", 25)
rd('oq', 'option_oi', 'QQQ', range(2018, 2024), 'oi_dte3650')
rd('os', 'option_oi', 'SPXW', [2022], 'oi_dte3650')
for v in ('oq', 'os'):
    show(con, f'{v} 同键重复', f"select date, count(*) keys, sum(c) nrows, count(*) filter (u > 1) diff_oi, min(a) / 3600000.0, max(b) / 3600000.0 from (select date, expiration, strike, \"right\", count(*) c, count(distinct open_interest) u, min(ms_of_day) a, max(ms_of_day) b from {v} group by all having c > 1) group by 1 order by 1", 40)
show(con, 'QQQ 持仓量发布时刻按月', "select date // 100 ym, count(distinct date) d, count(*) n, quantile_cont(ms_of_day, 0.01) / 3600000.0 p1, median(ms_of_day) / 3600000.0 med, quantile_cont(ms_of_day, 0.99) / 3600000.0 p99, count(distinct date) filter (ms_of_day >= 34200000) late_days, count(*) filter (ms_of_day >= 34200000) late from oq group by 1 order by 1", 80)
