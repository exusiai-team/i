"""持仓增量超过成交量的比例：逐月水平、按标的类别；再看哪些月份是持续性缺成交。只打印计数与比例。"""
from report_util import db, show

con = db()
con.execute("create table d as select sym, date, date // 100 ym, substr(sym, 1, 1) c, ninc, bad_same, exc_same, nvol from bday_doi where ninc > 0")
con.execute("create table e as select sym, date, max(vol) vol from bday_eod where src in ('extra', 'partial') group by 1, 2")
show(con, '逐月', """with v as (select date // 100 ym, sum(vol) vol from e group by 1) select d.ym, sum(ninc) inc, sum(bad_same) / sum(ninc) r, sum(bad_same) / sum(ninc) filter (sym in ('SPY','QQQ','IWM','AAPL','TSLA','AMZN','MSFT','NVDA','AMD','NFLX')) x, sum(exc_same) exc, any_value(v.vol) vol, sum(exc_same) / any_value(v.vol) exc_r
    from d join v using (ym) group by 1 order by 1""".replace("sum(bad_same) / sum(ninc) filter (sym in ('SPY','QQQ','IWM','AAPL','TSLA','AMZN','MSFT','NVDA','AMD','NFLX')) x", "sum(bad_same) filter (sym in ('SPY','QQQ','IWM','AAPL','TSLA','AMZN','MSFT','NVDA','AMD','NFLX')) / sum(ninc) filter (sym in ('SPY','QQQ','IWM','AAPL','TSLA','AMZN','MSFT','NVDA','AMD','NFLX')) core"), 140)
show(con, '2018-06 到 2021-06 逐周', "select strftime(date_trunc('week', strptime(date::varchar, '%Y%m%d')), '%Y%m%d') w, count(distinct date) d, sum(bad_same) / sum(ninc) r, sum(exc_same) exc from d where date between 20180601 and 20210630 and date not in (20191011, 20200504) group by 1 order by 1", 170)
show(con, '2019 年 3–12 月按标的（增量合约最多的 40 只）', "select sym, sum(ninc) inc, sum(bad_same) / sum(ninc) r, sum(exc_same) exc from d where date between 20190301 and 20191231 and date <> 20191011 group by 1 order by 2 desc limit 40", 40)
show(con, '2019 年 3–12 月按首字母', "select c, count(distinct sym) s, sum(bad_same) / sum(ninc) r from d where date between 20190301 and 20191231 and date <> 20191011 group by 1 order by 1", 30)
