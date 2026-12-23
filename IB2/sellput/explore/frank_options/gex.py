"""做市商伽马（120 天内到期）：<SPX 或 QQQ> <年>…。第 d 天早上公布的持仓量，配前一交易日收盘报价反推的波动率，所以开盘前就知道。
符号按通行假设：做市商多 call、空 put。写 out/：
prof_* ：每天一行，净伽马在现价 ±8% 网格上的值、离现价最近的零点（翻转位）
oi_*   ：每天每个行权价（现价 ±4%）的 call / put 持仓：全部到期合计，以及 5 天内各到期日单列"""
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

root = sys.argv[1]          # SPX（含 SPXW）/ QQQ
SYMS = ['SPX', 'SPXW'] if root == 'SPX' else [root]
OUT = Path('out')
OUT.mkdir(exist_ok=True)


def load(ds, cols, y):
    fr = []
    for s in SYMS:
        for path, _ in C.widest(C.listing(ds, s, y)):
            d = C.tmp()
            x = pl.read_parquet(C.fetch(path, d), columns=cols)
            C.rm(d)
            x = x.with_columns(pl.col('strike').cast(pl.Float64), pl.col('right').cast(pl.String), root=pl.lit(s))
            x = x.with_columns(dte=(C.d2i('expiration') - C.d2i('date')).dt.total_days()).filter(pl.col('dte').is_between(0, 120))
            fr.append(x)
    return pl.concat(fr).unique(C.KEY + ['root'], keep='last')


sq2pi = np.sqrt(2 * np.pi)


def ncdf(x):
    t = 1 / (1 + 0.2316419 * np.abs(x))
    p = np.exp(-x * x / 2) / sq2pi * t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
    return np.where(x >= 0, 1 - p, p)


def iv(px, F, K, T, call):
    lo, hi = np.full_like(px, 0.01), np.full_like(px, 3.0)
    for _ in range(40):
        s = (lo + hi) / 2
        d1 = (np.log(F / K) + s * s * T / 2) / (s * np.sqrt(T))
        d2 = d1 - s * np.sqrt(T)
        v = np.where(call, F * ncdf(d1) - K * ncdf(d2), K * ncdf(-d2) - F * ncdf(-d1))
        up = v < px
        lo, hi = np.where(up, s, lo), np.where(up, hi, s)
    return (lo + hi) / 2


GRID = np.round(np.arange(-0.08, 0.0801, 0.0025), 4)


def run(year):
    eod = [load('option_eod', C.KEY + ['bid', 'ask'], year)]
    if year > 2016:
        eod.append(load('option_eod', C.KEY + ['bid', 'ask'], year - 1).filter(pl.col('date') > (year - 1) * 10000 + 1215))
    eod = pl.concat(eod)
    oi = load('option_oi', C.KEY + ['open_interest'], year).filter(pl.col('date') < 20261101)
    days = sorted(eod['date'].unique().to_list())
    eod = {k[0]: v for k, v in eod.partition_by('date', as_dict=True).items()}
    oi = {k[0]: v for k, v in oi.partition_by('date', as_dict=True).items()}
    prof, tab = [], []
    for d in sorted(oi):
        prev = [x for x in days if x < d]
        if not prev:
            continue
        for pv in prev[:-6:-1]:                          # 前一天报价全空（供应商缺日）就再往前一天
            q = eod[pv].filter((pl.col('bid') > 0) & (pl.col('ask') >= pl.col('bid')) & (pl.col('ask') < 1e6)).with_columns(mid=(pl.col('bid') + pl.col('ask')) / 2)
            k = ['root', 'expiration', 'strike']
            j = (q.filter(pl.col('right') == 'C').select(*k, c='mid').join(q.filter(pl.col('right') == 'P').select(*k, p='mid'), on=k)
                 .with_columns(f=pl.col('strike') + pl.col('c') - pl.col('p'), g=(pl.col('c') - pl.col('p')).abs()).sort('g')
                 .group_by('root', 'expiration', maintain_order=True).head(5).group_by('root', 'expiration').agg(F=pl.col('f').median()))
            if j.height:
                break
        if not j.height:
            print('跳过', d, flush=True)
            continue
        # 只用价外合约反推波动率，同一行权价 call / put 共用
        m = q.join(j, on=['root', 'expiration']).with_columns(call=pl.col('right') == 'C')
        m = m.filter(pl.when(pl.col('call')).then(pl.col('strike') >= pl.col('F')).otherwise(pl.col('strike') < pl.col('F')))
        T0 = np.maximum((m['dte'].to_numpy() + 0.02), 0.02) / 365
        m = m.with_columns(iv=pl.Series(iv(m['mid'].to_numpy(), m['F'].to_numpy(), m['strike'].to_numpy(), T0, m['call'].to_numpy())))
        S = j.sort('expiration')['F'][0]
        o = oi[d].filter(pl.col('open_interest') > 0).join(m.select('root', 'expiration', 'strike', 'iv').unique(k), on=k, how='inner')
        o = o.filter(pl.col('iv').is_between(0.03, 2.5))
        if o.height < 50:
            continue
        K, s, T = o['strike'].to_numpy(), o['iv'].to_numpy(), np.maximum(o['dte'].to_numpy(), 0.27) / 365
        n = o['open_interest'].to_numpy() * np.where(o['right'].to_numpy() == 'C', 1.0, -1.0)
        X = S * (1 + GRID)[:, None]
        d1 = (np.log(X / K) + s * s * T / 2) / (s * np.sqrt(T))
        g = np.exp(-d1 * d1 / 2) / sq2pi / (X * s * np.sqrt(T))
        net = (g * n).sum(1) * 100 * (X[:, 0] ** 2) * 0.01 / 1e9           # 每 1% 波动的十亿美元
        z = [GRID[i] + (GRID[i + 1] - GRID[i]) * net[i] / (net[i] - net[i + 1]) for i in range(len(GRID) - 1) if net[i] * net[i + 1] < 0]
        flip = S * (1 + min(z, key=abs)) if z else None
        prof.append({'date': d, 'prev': pv, 's_prev': float(S), 'flip': flip, 'n_zero': len(z), 'net': net.tolist()})
        w = oi[d].filter(pl.col('strike').is_between(S * 0.96, S * 1.04)).with_columns(c=pl.when(pl.col('right') == 'C').then(pl.col('open_interest')).otherwise(0), p=pl.when(pl.col('right') == 'P').then(pl.col('open_interest')).otherwise(0))
        tab.append(w.group_by('date', 'strike').agg(pl.col('c').sum(), pl.col('p').sum()).with_columns(expiration=pl.lit(0, dtype=pl.Int32)).select('date', 'expiration', 'strike', 'c', 'p'))
        tab.append(w.filter(pl.col('dte') <= 5).group_by('date', 'expiration', 'strike').agg(pl.col('c').sum(), pl.col('p').sum()).select('date', 'expiration', 'strike', 'c', 'p'))
    pl.DataFrame(prof, infer_schema_length=None).write_parquet(OUT / f'prof_{root}_{year}.parquet')
    pl.concat(tab).sort('date', 'expiration', 'strike').write_parquet(OUT / f'oi_{root}_{year}.parquet', compression='zstd', compression_level=12)
    print(root, year, 'days', len(prof), 'no flip', sum(p['flip'] is None for p in prof))


for y in map(int, sys.argv[2:]):
    run(y)
