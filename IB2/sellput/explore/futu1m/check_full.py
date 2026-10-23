"""F5：核对全量下载的 data/extra/ohlc_1m（PLAN.md 九.5）。只读；第 6 项会对 10 个标的月重新请求（已扣过额度的标的，不再扣）。
python -B sellput/explore/futu1m/check_full.py [--no-refetch]
"""
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import futudata as fd  # noqa: E402
import hive  # noqa: E402
from paths import EXTRA, YF  # noqa: E402

START, THROUGH = (2020, 1), (2026, 9)
MONTHS = fd.months(START, THROUGH)
pl.Config(tbl_rows=-1, tbl_width_chars=200, fmt_str_lengths=60)


def files():
    print('== 1. 文件数与 .nodata 位置')
    rows = []
    for s in fd.SYMS:
        for y, m in MONTHS:
            p = fd.month_path(s, y, m)
            rows.append(dict(sym=s, ym=y * 100 + m, pq=p.exists(), nd=p.with_suffix('.nodata').exists()))
    f = pl.DataFrame(rows)
    print('标的', f['sym'].n_unique(), 'parquet', f['pq'].sum(), '.nodata', f['nd'].sum(),
          '两者都有', (f['pq'] & f['nd']).sum(), '都没有', (~f['pq'] & ~f['nd']).sum())
    first = f.filter('pq').group_by('sym').agg(first=pl.min('ym'))
    bad = f.filter('nd').join(first, on='sym', how='left').filter(pl.col('first').is_null() | (pl.col('ym') > pl.col('first')))
    print('上市后出现的 .nodata：', bad.height)
    if bad.height:
        print(bad)
    print('第一个有数据的月份不是 2020-01 的标的：')
    print(first.filter(pl.col('first') != 202001).sort('first'))
    tmp = list((EXTRA / fd.DATASET).rglob('*.tmp'))
    print('残留 .tmp：', len(tmp))


def schema():
    print('== 2. schema 与 hive.scan')
    ps = sorted((EXTRA / fd.DATASET).rglob('*.parquet'))
    base = pl.read_parquet_schema(ps[0])
    diff = [p for p in ps if pl.read_parquet_schema(p) != base]
    print('文件', len(ps), 'schema 不同', len(diff), diff[:5])
    print(dict(base))
    n = hive.scan('ohlc_1m').select(pl.len(), pl.col('underlying').n_unique()).collect()
    print('scan 行数 / 标的数：', n.row(0))


def calendar_check():
    print('== 3. 交易日与常规时段根数（ref/calendar；对每个标的只从它第一个有数据的日子起算）')
    cal = pl.concat([pl.read_parquet(p) for p in sorted((EXTRA / 'ref/calendar').glob('*.parquet'))])
    closed = set(cal.filter(pl.col('type') == 'full_close')['date'])
    early = set(cal.filter(pl.col('type') == 'early_close')['date'])
    d, days = date(2020, 1, 1), []
    while d <= date(2026, 9, 30):
        if d.weekday() < 5 and d.isoformat() not in closed:
            days.append(d.isoformat())
        d += timedelta(days=1)
    want = pl.DataFrame({'day': days}).with_columns(need=pl.when(pl.col('day').is_in(list(early))).then(210).otherwise(390))
    t = pl.col('time_key').str.slice(11, 5)
    got = (hive.scan('ohlc_1m').select('underlying', 'time_key')
           .with_columns(day=pl.col('time_key').str.slice(0, 10), reg=(t > '09:30') & (t <= '16:00'))
           .group_by('underlying', 'day').agg(bars=pl.len(), reg=pl.col('reg').sum())
           .collect(engine='streaming'))
    first = got.group_by('underlying').agg(first=pl.min('day'))
    exp = first.join(want, how='cross').filter(pl.col('day') >= pl.col('first')).drop('first')
    j = exp.join(got, on=['underlying', 'day'], how='full', coalesce=True)
    missing = j.filter(pl.col('bars').is_null())
    extra = j.filter(pl.col('need').is_null())
    short = j.filter(pl.col('reg') < pl.col('need'))
    over = j.filter(pl.col('reg') > pl.col('need'))
    print('应有标的日', exp.height, '缺的日子', missing.height, '日历外多出的日子', extra.height,
          '常规时段不足', short.height, '常规时段超出', over.height)
    if missing.height:
        print(missing.group_by('underlying').agg(n=pl.len(), days=pl.col('day').sort().head(8)).sort('n', descending=True))
    if extra.height:
        print(extra.group_by('day').agg(n=pl.len(), syms=pl.col('underlying').head(5)).sort('day'))
    if short.height:
        print('常规时段不足：按标的', )
        print(short.with_columns(gap=pl.col('need') - pl.col('reg')).group_by('underlying')
              .agg(days=pl.len(), gap_sum=pl.sum('gap'), worst=pl.max('gap')).sort('days', descending=True))
        print(short.sort('reg').head(15))
    if over.height:
        print(over.head(15))
    return got


def yf_close():
    print('== 4. 16:00 收盘价对 yfinance 日线（yf close 已按拆股调整，比值≈拆股倍数时注明）')
    rnd = random.Random(0)
    out = []
    for s in fd.SYMS:
        p = next((YF / n for n in (f'raw_{s}.parquet', f'{s}.parquet') if (YF / n).exists()), None)
        if p is None:
            continue
        y = pl.read_parquet(p, columns=['date', 'close']).filter(pl.col('date').is_between(date(2020, 1, 1), date(2026, 9, 30)))
        for d in rnd.sample(y['date'].to_list(), 5):
            f = fd.month_path(s, d.year, d.month)
            if not f.exists():
                continue
            k = pl.read_parquet(f, columns=['time_key', 'close']).filter(pl.col('time_key').str.starts_with(d.isoformat()))
            row = k.filter(pl.col('time_key').str.slice(11, 5) <= '16:00').tail(1)   # 半天市取 13:00 那根
            if row.height:
                out.append(dict(sym=s, src=p.name, day=d, tk=row['time_key'][0][11:16], futu=row['close'][0],
                                yf=y.filter(pl.col('date') == d)['close'][0]))
    r = pl.DataFrame(out).with_columns(ratio=pl.col('futu') / pl.col('yf'))
    r = r.with_columns(rel=(pl.col('ratio') - pl.col('ratio').round(0).clip(1)) / pl.col('ratio').round(0).clip(1))
    print('样本', r.height, '标的', r['sym'].n_unique(), '|相对差| 中位', r['rel'].abs().median(), '最大', r['rel'].abs().max())
    print('比值不≈1（拆股调整）的：')
    print(r.filter((pl.col('ratio') - 1).abs() > 0.01))
    print('|rel| > 0.1% 的：')
    print(r.filter(pl.col('rel').abs() > 1e-3))


def splits():
    print('== 5. 不复权：拆股前后最后一个交易日 16:00 收盘之比')
    cases = [('NVDA', '2024-06-07', '2024-06-10', 10), ('SOXL', '2021-03-01', '2021-03-02', 15),
             ('SOXX', '2024-03-06', '2024-03-07', 3), ('XLE', '2025-12-04', '2025-12-05', 2),
             ('TSLA', '2022-08-24', '2022-08-25', 3), ('AMZN', '2022-06-03', '2022-06-06', 20),
             ('GOOGL', '2022-07-15', '2022-07-18', 20), ('AAPL', '2020-08-28', '2020-08-31', 4)]
    for s, a, b, k in cases:
        c = []
        for d in (a, b):
            y, m = int(d[:4]), int(d[5:7])
            c.append(pl.read_parquet(fd.month_path(s, y, m), columns=['time_key', 'close'])
                     .filter(pl.col('time_key') == f'{d} 16:00:00')['close'][0])
        print(f'{s} {a} {c[0]:.2f} → {b} {c[1]:.2f}  比 {c[0] / c[1]:.2f}（拆股 {k}）')


def refetch():
    print('== 6. 随机 10 个标的月按月重新请求，与落盘逐值比较')
    from futu import OpenQuoteContext
    rnd = random.Random(1)
    pairs = [(s, y, m) for s in fd.SYMS for y, m in MONTHS if fd.month_path(s, y, m).exists()]
    q = OpenQuoteContext(host='127.0.0.1', port=11111)
    lim = fd.RateLimiter(*fd.RATE)
    try:
        for s, y, m in rnd.sample(pairs, 10):
            new = fd.fetch(q, s, *fd.month_bounds(y, m), lim)
            old = pl.read_parquet(fd.month_path(s, y, m))
            print(s, f'{y}-{m:02d}', old.shape, '相同' if old.equals(new) else f'不同：新 {new.shape}')
    finally:
        q.close()


if __name__ == '__main__':
    files()
    schema()
    calendar_check()
    yf_close()
    splits()
    if '--no-refetch' not in sys.argv:
        refetch()
