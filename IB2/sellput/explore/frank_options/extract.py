"""抽样：<标的> <年>…。从 1 分钟买一卖一报价里只留研究要的几个时刻，写 out/。
fly_*  ：今天和下一个到期日、现价 ±2.5% 的 call / put（蝶式用），多个时刻
put_*  ：45 天内、行权价在现价 55%–145% 的 put（卖 put 用），15:45 一个时刻
spot_* ：平价求出的标的价，多个时刻
2026-11 起不读（留给别的研究当样本外）。"""
import sys
import time
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

sym = sys.argv[1]
OUT = Path('out')
OUT.mkdir(exist_ok=True)
FLY = sym in ('SPXW', 'QQQ', 'SPY')
MS = [C.hm(9, 35), C.hm(9, 45), C.hm(10), C.hm(11), C.hm(12), C.hm(13), C.hm(14), C.hm(15), C.hm(15, 30), C.hm(15, 45), C.hm(15, 55), C.hm(16)]
SPOT_MS = MS if FLY else [C.hm(9, 45), C.hm(15, 45), C.hm(16)]
COLS = ['date', 'ms_of_day', 'expiration', 'strike', 'right', 'bid', 'ask', 'bid_size', 'ask_size']


def run(year):
    fly, put, spot = [], [], []
    for path, size in C.widest(C.listing('option_quote_1m', sym, year)):
        if '/year=2026/month=11/' in path or '/year=2026/month=12/' in path:
            continue
        t0 = time.time()
        d = C.tmp()
        f = C.fetch(path, d)
        q = (pl.scan_parquet(f).select(COLS).filter(pl.col('ms_of_day').is_in(SPOT_MS))
             .with_columns(pl.col('strike').cast(pl.Float64), pl.col('right').cast(pl.String)).collect(engine='streaming').unique(C.KEY + ['ms_of_day']))
        C.rm(d)
        q = q.with_columns(dte=(C.d2i('expiration') - C.d2i('date')).dt.total_days())
        s = C.spots(q.select(COLS[:7]))
        spot.append(s)
        # 每个时刻的现价：优先最近的未到期合约
        near = (s.with_columns(z=pl.col('expiration') == pl.col('date')).sort('z', 'expiration').group_by('date', 'ms_of_day', maintain_order=True)
                .first().select('date', 'ms_of_day', s0='fwd'))
        q = q.join(near, on=['date', 'ms_of_day'])
        m = pl.col('strike') / pl.col('s0')
        if FLY:
            e = q.select('date', 'expiration').unique().filter(pl.col('expiration') > pl.col('date')).group_by('date').agg(nxt=pl.col('expiration').min())
            x = q.join(e, on='date', how='left').filter((m > 0.975) & (m < 1.025) & ((pl.col('expiration') == pl.col('date')) | (pl.col('expiration') == pl.col('nxt'))))
            fly.append(x.select(COLS))
        put.append(q.filter((pl.col('ms_of_day') == C.hm(15, 45)) & (pl.col('right') == 'P') & (m > 0.55) & (m < 1.45) & (pl.col('ask') > 0)).select(COLS))
        print(path.split('/')[-1], f'{size / 1e6:.0f}MB', 'days', q['date'].n_unique(), 'rows', q.height, f'{time.time() - t0:.0f}s', flush=True)
    kw = dict(compression='zstd', compression_level=12)
    if fly:
        pl.concat(fly).sort('date', 'ms_of_day', 'expiration', 'right', 'strike').write_parquet(OUT / f'fly_{sym}_{year}.parquet', **kw)
    if put:
        pl.concat(put).sort('date', 'expiration', 'strike').write_parquet(OUT / f'put_{sym}_{year}.parquet', **kw)
        pl.concat(spot).sort('date', 'ms_of_day', 'expiration').write_parquet(OUT / f'spot_{sym}_{year}.parquet', **kw)


for y in map(int, sys.argv[2:]):
    run(y)
for p in sorted(OUT.iterdir()):
    print(p.name, p.stat().st_size)
