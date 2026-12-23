"""对照数据说明做的核对：重复行、现价推算误差、结算价来源、持仓量日期、缺日、月度到期日。只打印汇总。"""
import sys

import numpy as np
import polars as pl

import fly as F
from bt1 import frow, p
from lib import dt, hm, load, yf


def third_friday(d):
    x = dt(d)
    return x.weekday() == 4 and 15 <= x.day <= 21


def fly():
    f = F.Fly()
    y = yf('_GSPC')
    p('标普日线最后一天', max(y), '靠平价补的结算日', [d for d in f.days if d not in y])
    for m, nm in ((hm(16), '16:00'), (hm(15, 45), '15:45')):
        g = {}
        for (d, t, e), v in f.fwd.items():
            if t == m and e > d and d in y and (d not in g or e < g[d][0]):
                g[d] = (e, v)
        x = np.array([abs(v / y[d] - 1) for d, (_, v) in g.items()])
        p('SPXW 平价价格与标普收盘差', nm, '天数', len(x), '中位', f'{np.median(x):.4%}', '99%', f'{np.quantile(x, .99):.3%}', '最大', f'{x.max():.2%}')
    q = load('fly_SPXW_*.parquet')
    k = ['date', 'ms_of_day', 'expiration', 'strike', 'right']
    p('报价行数', q.height, '重复键', q.height - q.select(k).n_unique(), '卖价为0', q.filter(pl.col('ask') <= 0).height, '买价为0但卖价大于0', q.filter((pl.col('bid') <= 0) & (pl.col('ask') > 0)).height)
    o = load('oi_SPX_*.parquet')
    p('持仓表行数', o.height, '重复键', o.height - o.select('date', 'expiration', 'strike').n_unique())
    pr = load('prof_SPX_*.parquet').with_columns(gap=(pl.col('date').cast(pl.String).str.to_date('%Y%m%d') - pl.col('prev').cast(pl.String).str.to_date('%Y%m%d')).dt.total_days())
    days = [d for d in f.days if 20160101 <= d <= 20261031]
    p('交易日', len(days), '没有伽马表', [d for d in days if d not in f.prof], '持仓发布日比所配收盘晚几天', dict(pr['gap'].value_counts().sort('gap').iter_rows()))
    p('持仓表里不是交易日的日期数', len(set(pr['date'].to_list()) - set(f.days)))
    p('2019-08-28 在交易日里', 20190828 in f.days, '8-29、8-30 的前一交易日', f.prev.get(20190829), f.prev.get(20190830))
    for a, b in ((20200101, 20261031), (20160101, 20191231)):
        tr = f.run(a=a, b=b)[0]
        dd = [d for d in days if a <= d <= b]
        frow(f'{a // 10000} 起 去掉月度到期日（第三个周五）', [t for t in tr if not third_friday(t['d'])], dd)
        frow(f'{a // 10000} 起 只看月度到期日', [t for t in tr if third_friday(t['d'])], dd)


def etf(s):
    q = load(f'put_{s}_*.parquet')
    k = ['date', 'expiration', 'strike']
    p(s, 'put 报价行数', q.height, '重复键', q.height - q.select(k).n_unique(), '卖价为0', q.filter(pl.col('ask') <= 0).height, '每年最长到期天数',
      dict(q.with_columns(y=pl.col('date') // 10000, n=(pl.col('expiration').cast(pl.String).str.to_date('%Y%m%d') - pl.col('date').cast(pl.String).str.to_date('%Y%m%d')).dt.total_days()).group_by('y').agg(pl.col('n').max()).sort('y').iter_rows()))


if __name__ == '__main__':
    fly() if sys.argv[1] == 'fly' else etf(sys.argv[1])
