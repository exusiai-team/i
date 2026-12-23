"""做市商伽马（120 天内到期）：<SPX 或 QQQ> <年>…。第 d 天早上公布的持仓量，配前一交易日收盘报价反推的波动率，所以开盘前就知道。
符号按通行假设：做市商多 call、空 put。写 out/：
prof_* ：每天一行，净伽马在现价 ±8% 网格上的值、离现价最近的零点（翻转位）
oi_*   ：每天每个行权价（现价 ±4%）的 call / put 持仓：全部到期合计，以及 5 天内各到期日单列
SPX 和 SPXW 的收盘报价在 2020-08 到 2021-12 大片为空（买卖价都是 0）。那些天改用同一天 16:00 的 1 分钟报价（45 天内到期）反推波动率，
更远的到期借最远那期的同一条曲线；在报价正常的月份两种算法都算一遍，打印差多少。"""
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

root = sys.argv[1] if len(sys.argv) > 1 else 'SPX'          # SPX（含 SPXW）/ QQQ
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


def q1600(day, memo={}):
    """某天 16:00 的 1 分钟报价（SPX 用 SPXW 的）。按月读一次，只留 16:00。"""
    m = day // 100
    if m not in memo:
        memo.clear()
        fr = []
        s = 'SPXW' if root == 'SPX' else root
        for path, _ in C.widest(C.listing('option_quote_1m', s, m // 100)):
            if f'/month={m % 100:02d}/' in path:
                d = C.tmp()
                f = C.fetch(path, d)
                fr.append(pl.scan_parquet(f).select(C.KEY + ['ms_of_day', 'bid', 'ask']).filter(pl.col('ms_of_day') == C.hm(16))
                          .with_columns(pl.col('strike').cast(pl.Float64), pl.col('right').cast(pl.String)).collect(engine='streaming').unique(C.KEY))
                C.rm(d)
        memo[m] = pl.concat(fr) if fr else None
    q = memo[m]
    return None if q is None else q.filter(pl.col('date') == day)


def surface(q):
    """16:00 报价 → (最近一期远期价, {到期日: (标准化价位升序, 波动率)})。"""
    q = q.filter((pl.col('bid') > 0) & (pl.col('ask') >= pl.col('bid'))).with_columns(ms_of_day=pl.lit(0), dte=(C.d2i('expiration') - C.d2i('date')).dt.total_days())
    f = C.spots(q.select('date', 'ms_of_day', 'expiration', 'strike', 'right', 'bid', 'ask')).select('expiration', F='fwd')
    m = q.filter(pl.col('dte') > 0).join(f, on='expiration').with_columns(mid=(pl.col('bid') + pl.col('ask')) / 2, call=pl.col('right') == 'C')
    m = m.filter(pl.when(pl.col('call')).then(pl.col('strike') >= pl.col('F')).otherwise(pl.col('strike') < pl.col('F')))
    if m.height < 50:
        return None
    T = (m['dte'].to_numpy() + 0.02) / 365
    v = iv(m['mid'].to_numpy(), m['F'].to_numpy(), m['strike'].to_numpy(), T, m['call'].to_numpy())
    m = m.with_columns(iv=pl.Series(v), x=pl.Series(np.log(m['strike'].to_numpy() / m['F'].to_numpy()) / np.sqrt(T))).filter(pl.col('iv').is_between(0.03, 2.5)).sort('expiration', 'x')
    sf = {k[0]: (t['x'].to_numpy(), t['iv'].to_numpy()) for k, t in m.partition_by('expiration', as_dict=True, maintain_order=True).items() if t.height >= 10}
    return (float(m['F'][0]), sf) if sf else None


def lend(o, pv, S, sf):
    """给持仓表 o 的每一行配波动率：同一到期日没有就用日期最近的一期。"""
    ex = np.array([(C.date_of(e) - C.date_of(pv)).days for e in sf])
    ks = list(sf)
    v = np.empty(o.height)
    E, K = o['expiration'].to_numpy(), o['strike'].to_numpy()
    for e in np.unique(E):
        n = (C.date_of(int(e)) - C.date_of(pv)).days
        x, y = sf[ks[int(np.argmin(np.abs(ex - n)))]]
        i = E == e
        v[i] = np.interp(np.log(K[i] / S) / np.sqrt((n + 0.02) / 365), x, y)
    return o.with_columns(iv=pl.Series(v))


def gamma(o, S):
    o = o.filter(pl.col('iv').is_between(0.03, 2.5))
    if o.height < 50:
        return None
    K, s, T = o['strike'].to_numpy(), o['iv'].to_numpy(), np.maximum(o['dte'].to_numpy(), 0.27) / 365
    n = o['open_interest'].to_numpy() * np.where(o['right'].to_numpy() == 'C', 1.0, -1.0)
    X = S * (1 + GRID)[:, None]
    d1 = (np.log(X / K) + s * s * T / 2) / (s * np.sqrt(T))
    g = np.exp(-d1 * d1 / 2) / sq2pi / (X * s * np.sqrt(T))
    net = (g * n).sum(1) * 100 * (X[:, 0] ** 2) * 0.01 / 1e9           # 每 1% 波动的十亿美元
    z = [GRID[i] + (GRID[i + 1] - GRID[i]) * net[i] / (net[i] - net[i + 1]) for i in range(len(GRID) - 1) if net[i] * net[i + 1] < 0]
    return net, (S * (1 + min(z, key=abs)) if z else None), len(z)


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
    prof, tab, cmp, used = [], [], [], 0
    for d in sorted(oi):
        prev = [x for x in days if x < d]
        if not prev:
            continue
        pv = prev[-1]
        raw = eod[pv]
        q = raw.filter((pl.col('bid') > 0) & (pl.col('ask') >= pl.col('bid')) & (pl.col('ask') < 1e6)).with_columns(mid=(pl.col('bid') + pl.col('ask')) / 2)
        good = q.height / raw.height > 0.6
        o0 = oi[d].filter(pl.col('open_interest') > 0)
        r1 = r2 = S1 = None
        if good:
            k = ['root', 'expiration', 'strike']
            j = (q.filter(pl.col('right') == 'C').select(*k, c='mid').join(q.filter(pl.col('right') == 'P').select(*k, p='mid'), on=k)
                 .with_columns(f=pl.col('strike') + pl.col('c') - pl.col('p'), g=(pl.col('c') - pl.col('p')).abs()).sort('g')
                 .group_by('root', 'expiration', maintain_order=True).head(5).group_by('root', 'expiration').agg(F=pl.col('f').median()))
            # 只用价外合约反推波动率，同一行权价 call / put 共用
            m = q.join(j, on=['root', 'expiration']).with_columns(call=pl.col('right') == 'C')
            m = m.filter(pl.when(pl.col('call')).then(pl.col('strike') >= pl.col('F')).otherwise(pl.col('strike') < pl.col('F')))
            T0 = np.maximum((m['dte'].to_numpy() + 0.02), 0.02) / 365
            m = m.with_columns(iv=pl.Series(iv(m['mid'].to_numpy(), m['F'].to_numpy(), m['strike'].to_numpy(), T0, m['call'].to_numpy())))
            S1 = float(j.sort('expiration')['F'][0])
            r1 = gamma(o0.join(m.select('root', 'expiration', 'strike', 'iv').unique(k), on=k, how='inner'), S1)
        S, r = S1, r1
        if r1 is None or d // 100 in CHECK:
            z = q1600(pv)
            z = surface(z) if z is not None and z.height else None
            if z:
                r2 = gamma(lend(o0, pv, *z), z[0])
            if r1 is None:
                if r2 is None:
                    print('跳过', d, flush=True)
                    continue
                S, r, used = z[0], r2, used + 1
            elif r2 is not None:
                cmp.append((r1[1], r2[1], S1, float(np.interp(0, GRID, r1[0])), float(np.interp(0, GRID, r2[0])), z[0]))
        net, flip, nz = r
        prof.append({'date': d, 'prev': pv, 's_prev': S, 'flip': flip, 'n_zero': nz, 'net': net.tolist()})
        w = oi[d].filter(pl.col('strike').is_between(S * 0.96, S * 1.04)).with_columns(c=pl.when(pl.col('right') == 'C').then(pl.col('open_interest')).otherwise(0), p=pl.when(pl.col('right') == 'P').then(pl.col('open_interest')).otherwise(0))
        tab.append(w.group_by('date', 'strike').agg(pl.col('c').sum(), pl.col('p').sum()).with_columns(expiration=pl.lit(0, dtype=pl.Int32)).select('date', 'expiration', 'strike', 'c', 'p'))
        tab.append(w.filter(pl.col('dte') <= 5).group_by('date', 'expiration', 'strike').agg(pl.col('c').sum(), pl.col('p').sum()).select('date', 'expiration', 'strike', 'c', 'p'))
    pl.DataFrame(prof, infer_schema_length=None).write_parquet(OUT / f'prof_{root}_{year}.parquet')
    pl.concat(tab).sort('date', 'expiration', 'strike').write_parquet(OUT / f'oi_{root}_{year}.parquet', compression='zstd', compression_level=12)
    print('G|', root, year, 'days', len(prof), 'no flip', sum(p['flip'] is None for p in prof), '改用16:00报价的天数', used, flush=True)
    if cmp:
        x = [abs(b / a - 1) for a, b, *_ in cmp if a and b]
        print('G| 两种算法对比 天数', len(cmp), '翻转位差 中位/90%', f'{np.median(x):.3%} {np.quantile(x, .9):.3%}', '前收处伽马正负一致', f'{np.mean([(c[3] > 0) == (c[4] > 0) for c in cmp]):.1%}',
              '现价差 中位', f'{np.median([abs(c[5] / c[2] - 1) for c in cmp]):.3%}', flush=True)


CHECK = {202003, 202006, 202007, 202201, 202202, 202206} if root == 'SPX' else set()
if __name__ == '__main__':
    for y in map(int, sys.argv[2:]):
        run(y)
