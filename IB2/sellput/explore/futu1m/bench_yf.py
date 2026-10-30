"""评估：yf 日线 / 日内线需求能否改由 data/extra/ohlc_1m（富途 1 分钟、不复权、含盘前盘后）聚合得到。只读，不联网。
  1. 速度：hive.scan('ohlc_1m', 标的, a, b) → 常规时段日线 / 1h / 5m 聚合的耗时
  2. 日线对 IB ib_1d（SOXL）与 yf_daily / yf_raw（SPY、IWM、QQQ、SOXL）：OHLC 相对差、缺天
  3. 1h / 5m 对 yf_1h / yf_5m（SPY、IWM，含盘前盘后）
python -B sellput/explore/futu1m/bench_yf.py
"""
import sys
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive  # noqa: E402
from paths import EXTRA, LOCAL  # noqa: E402

A, B = date(2020, 1, 1), date(2026, 9, 30)
pl.Config(tbl_rows=-1, tbl_width_chars=200)


def bars(sym, a=A, b=B):
    """富途 time_key 是 bar 结束时刻（04:01 = 04:00–04:01）；换成 bar 开始时刻 ts，与 yf / IB 一致。"""
    return (hive.scan('ohlc_1m', sym, a, b)
            .select(ts=pl.col('time_key').str.to_datetime('%Y-%m-%d %H:%M:%S') - pl.duration(minutes=1),
                    open='open', high='high', low='low', close='close', volume='volume'))


def _early():
    cal = pl.concat([pl.read_parquet(p) for p in sorted((EXTRA / 'ref/calendar').glob('*.parquet'))])
    return cal.filter(pl.col('type') == 'early_close')['date'].str.to_date().implode()


EARLY = _early()


def daily(lf):
    """常规时段 09:30 → 收盘：半天市（ref/calendar early_close）13:00 收，之后到 17:00 的盘后 bar 不算。"""
    t, d = pl.col('ts').dt.time(), pl.col('ts').dt.date()
    cut = pl.when(d.is_in(EARLY)).then(pl.lit(dtime(13, 0))).otherwise(pl.lit(dtime(16, 0)))
    return (lf.filter((t >= dtime(9, 30)) & (t < cut))
            .group_by(date=d)
            .agg(pl.col('open').sort_by('ts').first(), pl.max('high'), pl.min('low'),
                 pl.col('close').sort_by('ts').last(), pl.sum('volume'))
            .sort('date'))


def resample(lf, every):
    """含盘前盘后。1h 照 yf 切法：盘前 / 盘后按整点，常规时段从 09:30 起每小时（09:00 一根只到 09:30，15:30 一根只到 16:00）。"""
    ts, t = pl.col('ts'), pl.col('ts').dt.time()
    if every == '1h':
        rth = (t >= dtime(9, 30)) & (t < dtime(16, 0))
        k = pl.when(rth).then((ts - pl.duration(minutes=30)).dt.truncate('1h') + pl.duration(minutes=30)).otherwise(ts.dt.truncate('1h'))
    else:
        k = ts.dt.truncate(every)
    return (lf.sort('ts').group_by(k.alias('k'), maintain_order=True)
            .agg(pl.first('open'), pl.max('high'), pl.min('low'), pl.last('close'), pl.sum('volume')).rename({'k': 'ts'}))


def timed(f, n=3):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        r = f()
        best = min(best, time.perf_counter() - t0)
    return r, best


def speed():
    print('== 1. 速度（3 次取最快）')
    for sym, a, b, lab in [('SPY', A, B, '全段 81 月'), ('SPY', date(2024, 3, 1), date(2024, 3, 31), '单月'),
                           ('SPY', date(2024, 3, 15), date(2024, 3, 15), '单日'), ('SOXL', A, B, 'SOXL 全段')]:
        d, t1 = timed(lambda: daily(bars(sym, a, b)).collect())
        _, t2 = timed(lambda: resample(bars(sym, a, b), '5m').collect())
        _, t3 = timed(lambda: resample(bars(sym, a, b), '1h').collect())
        print(f'{sym} {lab}: 日线 {d.height} 行 {t1*1e3:.0f} ms，5m {t2*1e3:.0f} ms，1h {t3*1e3:.0f} ms')
    _, t = timed(lambda: hive.scan('ohlc_1m').select(pl.len()).collect(), 1)
    print(f'整数据集 60 标的计行数：{t*1e3:.0f} ms')
    _, t = timed(lambda: daily(hive.scan('ohlc_1m', None, A, B).rename({'underlying': 'u'})
                               .select(ts=pl.col('time_key').str.to_datetime('%Y-%m-%d %H:%M:%S') - pl.duration(minutes=1),
                                       *'open high low close volume'.split())).collect(), 1)
    print(f'整数据集一次聚合日线（不分标的，只测吞吐）：{t:.1f} s')


def cmp(f, ref, name, on='date'):
    j = f.join(ref, on=on, how='full', suffix='_r', coalesce=True)
    only_f, only_r = j.filter(pl.col('close_r').is_null()).height, j.filter(pl.col('close').is_null()).height
    both = j.drop_nulls(['close', 'close_r'])
    out = {'name': name, '共同': both.height, '仅富途': only_f, '仅参照': only_r}
    for c in ('open', 'high', 'low', 'close'):
        if c + '_r' in both.columns and both[c + '_r'].null_count() < both.height:
            r = both.select(((pl.col(c) / pl.col(c + '_r') - 1).abs()).alias('r')).drop_nulls()['r']
            out[c + ' 中位'] = float(r.median())
            out[c + ' >1e-3 占比'] = float((r > 1e-3).mean())
    if 'volume_r' in both.columns:
        out['vol 比中位'] = float((both['volume'] / both['volume_r']).median())
    return out


def vs_daily():
    print('== 2. 日线对照（富途常规时段聚合 vs IB / yf）')
    rows = []
    ib = pl.concat([pl.read_parquet(f) for f in hive.files('ib_1d', 'SOXL', root=LOCAL)]).select(
        'date', 'open', 'high', 'low', 'close', 'volume').unique('date')
    f = daily(bars('SOXL', ib['date'].min(), ib['date'].max())).collect()
    rows.append(cmp(f, ib, 'SOXL vs IB 1d'))
    for s in ('SPY', 'IWM', 'QQQ', 'SOXL'):
        for ds in ('yf_daily', 'yf_raw'):
            if not hive.files(ds, s):
                continue
            r = hive.read(ds, s)
            r = r.select([c for c in ('date', 'open', 'high', 'low', 'close', 'volume') if c in r.columns])
            r = r.filter(pl.col('date').is_between(A, B))
            rows.append(cmp(daily(bars(s)).collect(), r, f'{s} vs {ds}'))
    print(pl.DataFrame(rows).transpose(include_header=True, column_names='name'))
    j = f.join(ib, on='date', how='full', suffix='_r', coalesce=True)
    print('SOXL：仅富途的日子', j.filter(pl.col('close_r').is_null())['date'].to_list())
    print(j.drop_nulls(['close', 'close_r']).filter((pl.col('close') / pl.col('close_r') - 1).abs() > 1e-3)
          .select('date', 'close', 'close_r', 'open', 'open_r'))


def vs_intraday():
    print('== 3. 日内线对照（含盘前盘后，按共同时间戳）')
    rows = []
    for s in ('SPY', 'IWM'):
        for iv in ('5m', '1h'):
            y = hive.read(f'yf_{iv}', s).with_columns(pl.col('ts').dt.replace_time_zone(None).dt.cast_time_unit('us'))
            a, b = y['ts'].min().date(), min(y['ts'].max().date(), B)
            f = resample(bars(s, a, b), iv).collect()
            rows.append(cmp(f, y.filter(pl.col('ts').dt.date() <= b), f'{s} {iv} vs yf', on='ts'))
    print(pl.DataFrame(rows).transpose(include_header=True, column_names='name'))


if __name__ == '__main__':
    speed()
    vs_daily()
    vs_intraday()
