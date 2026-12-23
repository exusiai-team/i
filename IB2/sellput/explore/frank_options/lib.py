"""回测公用：读缓存、日历、费用、统计。"""
import math
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

OUT = Path('out')
END = 20261031          # 2026-11 起不读


def hm(h, m=0):
    return (h * 60 + m) * 60_000


def load(pat):
    fs = sorted(OUT.glob(pat))
    if not fs:
        raise FileNotFoundError(pat)
    return pl.concat([pl.read_parquet(f) for f in fs]).filter(pl.col('date') <= END)


def dt(i):
    return date(i // 10000, i // 100 % 100, i % 100)


def days_between(a, b):
    return (dt(b) - dt(a)).days


def yf(sym):
    """yfinance 日线（在 bucket 的 yf_daily）：{yyyymmdd: close}；离线测试时读 out/yf_<sym>.parquet。"""
    f = OUT / f'yf_{sym}.parquet'
    if not f.exists():
        import common as C
        d = C.tmp()
        x = [p for p, _ in C.listing('yf_daily', sym)]
        x = [p for p in x if p.endswith(f'/{sym}.parquet')] or x
        f = C.fetch(x[0], d)
    t = pl.read_parquet(f).select(pl.col('date').dt.strftime('%Y%m%d').cast(pl.Int64), 'close').drop_nulls()
    return dict(zip(t['date'].to_list(), t['close'].to_list()))


def ibkr(px, n, fee):
    """IBKR Pro 分档佣金（每张）加第三方费用 fee（每张），单位美元。"""
    c = 0.65 if px >= 0.10 else 0.50 if px >= 0.05 else 0.25
    return n * (c + fee)


# ---------------------------------------------------------------- 统计
def tstat(x):
    x = np.asarray(x, float)
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else float('nan')


def boot(x, block=5, n=4000, seed=7):
    """按连续 block 笔成块重抽，返回均值的 90% 区间。"""
    x = np.asarray(x, float)
    if len(x) < 10:
        return float('nan'), float('nan')
    r = np.random.default_rng(seed)
    k = math.ceil(len(x) / block)
    i = (r.integers(0, len(x), (n, k))[:, :, None] + np.arange(block)) % len(x)
    m = x[i.reshape(n, -1)[:, :len(x)]].mean(1)
    return float(np.quantile(m, 0.05)), float(np.quantile(m, 0.95))


def curve(daily, days):
    """daily: {日: 当日收益率}；days：全部交易日。返回年化、夏普、最大回撤。"""
    r = np.array([daily.get(d, 0.0) for d in days])
    if len(r) < 2 or r.std() == 0:
        return dict(ann=0.0, sharpe=float('nan'), mdd=0.0, tot=0.0)
    e = np.cumprod(1 + r)
    pk = np.maximum.accumulate(np.concatenate([[1.0], e]))[1:]
    return dict(ann=e[-1] ** (252 / len(r)) - 1, sharpe=r.mean() / r.std(ddof=1) * math.sqrt(252), mdd=float((e / pk - 1).min()), tot=e[-1] - 1)


def by_year(tr, key):
    g = defaultdict(list)
    for t in tr:
        g[t['d'] // 10000].append(t[key])
    return {y: v for y, v in sorted(g.items())}


def book(q):
    """报价表 → {(date, ms, exp, right): (strikes, bid, ask)}，行权价升序。"""
    q = q.sort('date', 'ms_of_day', 'expiration', 'right', 'strike')
    k = q.select('date', 'ms_of_day', 'expiration', 'right')
    ch = k.with_row_index('i').group_by('date', 'ms_of_day', 'expiration', 'right', maintain_order=True).agg(pl.col('i').first(), n=pl.len())
    K, b, a = q['strike'].to_numpy(), q['bid'].to_numpy(), q['ask'].to_numpy()
    return {(d, m, e, r): (K[i:i + n], b[i:i + n], a[i:i + n]) for d, m, e, r, i, n in ch.iter_rows()}


def quote(bk, key, k):
    v = bk.get(key)
    if v is None:
        return None
    i = int(np.searchsorted(v[0], k - 1e-6))
    if i >= len(v[0]) or abs(v[0][i] - k) > 1e-6:
        return None
    return float(v[1][i]), float(v[2][i])
