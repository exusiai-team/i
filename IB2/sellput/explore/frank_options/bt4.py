"""查 2020-11 到 2021-12 为什么没有伽马表：各规格收盘报价和持仓量每月有多少行有效。只打印行数。"""
import sys

import polars as pl

import common as C
from bt1 import p


def fly():
    for ds, cols in (('option_eod', ['bid', 'ask', 'close', 'volume']), ('option_oi', ['open_interest'])):
        for s in ('SPX', 'SPXW'):
            for y in (2020, 2021, 2022):
                for path, size in C.listing(ds, s, y):
                    d = C.tmp()
                    x = pl.read_parquet(C.fetch(path, d), columns=C.KEY + cols)
                    C.rm(d)
                    x = x.with_columns(m=pl.col('date') // 100, dte=(C.d2i('expiration') - C.d2i('date')).dt.total_days()).filter(pl.col('dte').is_between(0, 120))
                    if ds == 'option_eod':
                        g = x.group_by('m').agg(天=pl.col('date').n_unique(), 行=pl.len(), 买价有效=((pl.col('bid') > 0) & (pl.col('ask') >= pl.col('bid'))).mean().round(2), 卖价有效=(pl.col('ask') > 0).mean().round(2), 有成交=(pl.col('volume') > 0).mean().round(2))
                    else:
                        g = x.group_by('m').agg(天=pl.col('date').n_unique(), 行=pl.len(), 持仓大于0=(pl.col('open_interest') > 0).mean().round(2))
                    p(path.split('/')[-1], f'{size / 1e6:.1f}MB', ' | '.join(' '.join(map(str, r)) for r in g.sort('m').iter_rows()))


if __name__ == '__main__' and sys.argv[1] == 'fly':
    fly()
