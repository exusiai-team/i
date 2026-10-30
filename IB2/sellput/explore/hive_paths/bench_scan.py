"""现行读法（hive.dirs 剪目录 → 按文件名挑超集 → scan 文件列表）对比 polars hive 载入（scan_parquet 的 glob + hive_partitioning，
按 underlying / year / month 过滤），看快慢、结果是否逐值相同。三种回测里的真实读法：
  eod   market._eod_chain：一个标的全段 EOD 链（IWM dte50，2020-01 → 2026-09）
  day   market._raw_day：一天的 1 分钟报价，按两条腿的行权价读（每单都调）
  month market._snapshot_month：一个月 1 分钟报价，minute ≤ 16:00（建分钟快照）
hive 读法两种 glob：整个数据集 option_*/**/*.parquet（polars 先列全部分区再按键剪），只列该标的 underlying=SYM/**/*.parquet。
python -B sellput/explore/hive_paths/bench_scan.py [--prof eod|day|month]
"""
import statistics
import sys
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(IB2), str(IB2 / 'download')]
import hive  # noqa: E402
import thetadl as T  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

HIVE_SCHEMA = {'underlying': pl.String, 'year': pl.Int16, 'month': pl.Int8}      # 按月分区的 hive 键
KEYS = {'option-eod': ['date', 'expiration', 'strike', 'right'],
        'option-quote': ['date', 'minute', 'expiration', 'strike', 'right']}


def hive_lazy(endpoint, sym, params, a, b, whole=True):
    """polars hive 载入：分区键过滤 + 与 _subset 同样的交易日界、口径条件和研究视图。"""
    ds = hive.dataset_of(endpoint, params)
    glob = hive.EXTRA / ds / ('**' if whole else f'underlying={sym}/**') / '*.parquet'
    lf = pl.scan_parquet(glob, hive_partitioning=True, hive_schema=HIVE_SCHEMA)
    ym = pl.col('year').cast(pl.Int32) * 100 + pl.col('month').cast(pl.Int32)
    lf = lf.filter(ym.is_between(a.year * 100 + a.month, b.year * 100 + b.month))
    if whole:
        lf = lf.filter(pl.col('underlying') == sym)
    first = next(f for d in hive.dirs(ds, sym, a=a, b=b) for f in d.glob('*.parquet'))
    schema = T._schema(first)
    job = T.Job(endpoint, sym, a, b, first, params)
    lf = lf.drop('underlying', 'year', 'month').filter(T._day_between(endpoint, a, b, schema))
    cond = T._scope(job, pl.col('date'), pl.col('expiration'), pl.col('right'), pl.col('minute'))
    return T.research_view(lf, endpoint, sort=False, where=cond, ny=T._clock(schema, a, b))


def cases():
    p = mk._raw_params('IWM', ())
    d = date(2024, 5, 3)
    day = mk._raw_day('IWM', d).filter(pl.col('date') == d).select('strike').unique().sort('strike').collect()['strike']
    ks = [day[len(day) // 2], day[len(day) // 2 - 3]]
    eod_p = {'max_dte': 50}
    a0, b0 = date(2020, 1, 2), date(2026, 9, 23)
    post_eod = lambda lf: (lf.filter((pl.col('date') >= a0) & (pl.col('date') <= b0)
                                     & ((pl.col('expiration') - pl.col('date')).dt.total_days() <= 45))
                           .select('date', 'expiration', 'strike', 'right', 'bid', 'ask').collect(engine='in-memory'))
    post_day = lambda lf: lf.filter((pl.col('date') == d) & pl.col('strike').is_in(ks)).collect()
    a1, b1 = date(2024, 5, 1), date(2024, 5, 31)
    post_month = lambda lf: lf.filter(pl.col('minute') <= dtime(16, 0)).collect(engine='streaming')
    return {
        'eod': ('option-eod', eod_p, a0, b0, post_eod),
        'day': ('option-quote', p, d, d, post_day),
        'month': ('option-quote', p, a1, b1, post_month),
    }


def run(name, how):
    endpoint, params, a, b, post = cases()[name]
    if how == 'now':
        lf = T.load_cached(endpoint, 'IWM', params, a, b, lazy=True)
    else:
        lf = hive_lazy(endpoint, 'IWM', params, a, b, whole=(how == 'hive_all'))
    return post(lf)


def main():
    if '--prof' in sys.argv:
        from pyinstrument import Profiler
        name = sys.argv[sys.argv.index('--prof') + 1]
        for how in ('now', 'hive_sym', 'hive_all'):
            run(name, how)                                           # 热身
            pr = Profiler()
            pr.start()
            for _ in range(5):
                run(name, how)
            pr.stop()
            print(f'===== {name} {how}')
            print(pr.output_text(unicode=True, show_all=False)[:4000])
        return
    for name in ('eod', 'day', 'month'):
        ref = run(name, 'now')
        k = KEYS[cases()[name][0]]
        for how in ('hive_sym', 'hive_all'):
            got = run(name, how)
            same = got.sort(k).equals(ref.sort(k))
            print(f'{name:5s} {how:8s} 行数 {got.height} vs {ref.height}  逐值相同 {same}')
        ts = {h: [] for h in ('now', 'hive_sym', 'hive_all')}
        n = 3 if name == 'month' else 10
        for _ in range(n):                                           # 交替跑，减小抖动
            for h in ts:
                t0 = time.perf_counter()
                run(name, h)
                ts[h].append(time.perf_counter() - t0)
        print(f'{name:5s} 中位耗时 ' + '  '.join(f'{h} {statistics.median(v) * 1000:.1f} ms' for h, v in ts.items()))


if __name__ == '__main__':
    main()
