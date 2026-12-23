"""把 EOD 的两类疑点和同日的逐笔、1 分钟报价对上：整天成交量为 0 的两个交易日；周五的 EOD 是不是盘中快照。只读，只打印计数。"""
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()


def files(ds, sym, ym, pick):
    ps = []
    for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and pick in p:
            ps.append(dict(q, path=p))
    return [max(ps, key=C.rank)['path']] if ps else []


def view(name, ps):
    g = C.fetch(ps, Path('dl'))
    con.execute(f"create or replace view {name} as select * from read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false)")


con.execute('create table a (what varchar, sym varchar, date int, eod_n bigint, eod_vol bigint, eod_cnt bigint, eod_quoted bigint, tq_n bigint, tq_vol bigint)')
con.execute('create table b (sym varchar, date int, created double, nq bigint, eq_created bigint, eq_close bigint, eod_vol bigint, tq_vol bigint, tq_vol_before bigint)')
for d in (20161010, 20170626):
    for s in ('SPY', 'QQQ', 'AAPL', 'AMZN', 'TSLA', 'SPXW', 'IWM', 'XLE'):
        e, t = files('option_eod', s, d // 100, 'dte3650'), files('option_trade_quote', s, d // 100, 'tq_')
        if not e or not t:
            print('没有文件', s, d, len(e), len(t))
            continue
        view('e', e)
        view('t', t)
        con.execute(f"""insert into a with x as (select date::int date, count(*) n, sum(volume) v, sum("count") c, count(*) filter (ask > 0) q from e group by 1), y as (select date::int date, count(*) n, sum(size) v from t group by 1)
            select '{d}', '{s}', x.date, x.n, x.v, x.c, x.q, y.n, y.v from x left join y using (date) where abs(d8(x.date) - d8({d})) <= 4""")
for d, ss in ((20160304, ('QQQ', 'SPXW', 'SLV')), (20160408, ('SPXW', 'SLV')), (20160610, ('GLD', 'IWM')), (20160722, ('TSLA', 'TLT', 'XLE')), (20161125, ('GLD', 'TLT', 'TSLA')), (20170217, ('TSLA', 'TLT')), (20181019, ('AMZN', 'AAPL', 'AMD')),
              (20181116, ('SPXW', 'QQQ', 'SLV')), (20181123, ('AMZN', 'AAPL')), (20170512, ('GLD', 'QQQ')), (20180216, ('TSLA', 'SPXW'))):
    for s in ss:
        e, t, q = files('option_eod', s, d // 100, 'dte3650'), files('option_trade_quote', s, d // 100, 'tq_'), files('option_quote_1m', s, d // 100, 'dte45')
        if not (e and t and q):
            print('没有文件', s, d, len(e), len(t), len(q))
            continue
        view('e', e)
        view('t', t)
        view('q', q)
        c = con.execute(f'select mode(created_ms_of_day) from e where date = {d}').fetchone()[0]
        close = con.execute(f"select max(ms_of_day) from q where date = {d}").fetchone()[0]
        con.execute(f"""insert into b with x as (select expiration::int exp, strike, "right" cp, bid, ask, volume from e where date = {d}), m as (select expiration::int exp, strike, "right" cp, max(bid) filter (ms_of_day = {c} // 60000 * 60000) b1, max(ask) filter (ms_of_day = {c} // 60000 * 60000) a1,
            max(bid) filter (ms_of_day = {min(close, 57600000) if s not in ('SPXW', 'QQQ', 'IWM', 'GLD') else close}) b2, max(ask) filter (ms_of_day = {min(close, 57600000) if s not in ('SPXW', 'QQQ', 'IWM', 'GLD') else close}) a2 from q where date = {d} group by all)
            select '{s}', {d}, {c} / 3600000.0, count(*), count(*) filter (abs(bid - b1) < 1e-6 and abs(ask - a1) < 1e-6), count(*) filter (abs(bid - b2) < 1e-6 and abs(ask - a2) < 1e-6), (select sum(volume) from x), (select sum(size) from t where date = {d}), (select sum(size) from t where date = {d} and ms_of_day <= {c})
            from x join m using (exp, strike, cp)""")
show(con, '整天没有成交量的日子：EOD 与逐笔', 'select * from a order by 1, 2, 3')
show(con, '盘中快照：EOD 报价等于创建那一分钟还是收盘，EOD 量等于创建时刻前的逐笔量还是全天', 'select sym, date, created, nq, eq_created / nq r_created, eq_close / nq r_close, eod_vol, tq_vol_before, tq_vol from b order by date, sym')
