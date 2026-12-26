"""为什么有些月份的 Greeks 一行都没收：看对照用了几行，再把对照日全部到期日都算进来重比；顺便看官方对买价是 0 的合约怎么算 IV。只打印计数和比例。"""
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np

import common as C
import rep_s_util as U

con = duckdb.connect()
sym = lambda p: re.search(r'underlying=([^/]+)', p)[1]   # noqa: E731
mon = lambda p: int(re.search(r'_(\d{6})(?:_early)?\.parquet', p)[1])   # noqa: E731
ff = lambda p: f"read_parquet('{p}', hive_partitioning = false)"   # noqa: E731
K = 'expiration, strike, "right"'
_nd = np.vectorize(lambda x: 0.5 * (1 + math.erf(x / 1.4142135623730951)), otypes=[float])
ndtr = lambda a: _nd(np.asarray(a, float))   # noqa: E731
ymd = lambda d: date(d // 10000, d // 100 % 100, d % 100)   # noqa: E731
NY = ZoneInfo('America/New_York')


@lru_cache(None)
def days(d, e):
    """官方的天数：两个纽约午夜之间的实际秒数向下取整，跨过 3 月拨快那天会少一天。"""
    t = lambda v: datetime(v // 10000, v // 100 % 100, v % 100, tzinfo=NY).timestamp()   # noqa: E731
    return max(math.floor((t(e) - t(d)) / 86400 + 1e-9), 0)


COLS = 'delta theta vega rho epsilon lambda implied_volatility gamma vanna charm vomma veta d1 d2'.split()


def reprice(x, r):
    """用 IV 反算价格和买卖中间价差多少（超过 1 分且超过 1% 算不合），再比 delta。"""
    T = np.array([days(int(d), int(e)) for e, d in zip(x['expiration'], x['d'])]) / 365
    S, X, v, call = x['s'].astype(float), x['strike'].astype(float), x['iv'].astype(float), np.char.startswith(x['r'].astype(str), 'C')
    with np.errstate(all='ignore'):
        d1 = (np.log(S / X) + (r + v * v / 2) * T) / (v * np.sqrt(T))
        d2 = d1 - v * np.sqrt(T)
        D = X * np.exp(-r * T)
        c = S * ndtr(d1) - D * ndtr(d2)
        pr = np.where(call, c, c - S + D)
        mid = (x['bid'].astype(float) + x['ask'].astype(float)) / 2
        de = np.where(call, ndtr(d1), ndtr(d1) - 1)
        ok = T > 0
        bad = ok & ~(np.abs(pr - mid) <= np.maximum(0.011, 0.011 * mid))
        dd = ok & ~(np.abs(de - np.ma.filled(x['delta'].astype(float), np.nan)) <= np.maximum(0.0005, 0.011 * np.abs(de)))
    return int(bad.sum()), int(dd.sum()), int((~ok).sum())



st = json.load(open(C.fetch_path(['_meta/repair/greeks_rebuild_progress.json'], Path('dl'))['_meta/repair/greeks_rebuild_progress.json'][0]))
W = {k: v for k, v in st['groups'].items() if str(v.get('status')).startswith('IV 和')} | {k: st['groups'][k] for k in ('OEX|202111', 'SPXW|202011', 'XSP|202103') if k in st['groups']}
F = {k: U.cands('option_greeks_eod', k.split('|')[0], int(k.split('|')[1])) for k in W}
got = {k: v[0] for k, v in C.fetch_path(sorted({p for v in F.values() for p in v[:2]}), Path('dl')).items()}
for k, v in sorted(W.items()):
    f = next((got[p] for p in F[k] if p in got), None)
    if not f or not v.get('check_day'):
        print('HX', k, '没有文件', v.get('check_day'), sep='\t')
        continue
    q = lambda w: con.execute(f"""select date::int d, expiration, strike, "right"::varchar r, bid, ask, underlying_price s, implied_volatility iv, delta, d1, coalesce(iv_error, 0) er from {ff(f)} where date::int = {v['check_day']} and implied_volatility > 0 and underlying_price > 0 and {w}""").fetchnumpy()   # noqa: E731
    x = q('bid > 0 and ask > 0 and abs(coalesce(iv_error, 0)) <= 1e-4')
    T = np.array([days(int(d), int(e)) for e, d in zip(x['expiration'], x['d'])]) / 365
    m, vv = T >= 20 / 365, x['iv'].astype(float)
    with np.errstate(all='ignore'):
        rr = (x['d1'].astype(float) * vv * np.sqrt(T) - np.log(x['s'].astype(float) / x['strike'].astype(float))) / T - vv * vv / 2
    r = float(np.median(rr[m])) if m.any() else 0.0
    cut = lambda x, m: {a: b[m] for a, b in x.items()}   # noqa: E731
    y = cut(x, T >= 2 / 365)
    a = reprice(y, r) if len(y['d']) else (0, 0, 0)
    z = q('bid = 0 and ask > 0 and abs(coalesce(iv_error, 0)) <= 1e-4')
    z = cut(z, np.array([days(int(d), int(e)) >= 2 for e, d in zip(z['expiration'], z['d'])], dtype=bool)) if len(z['d']) else z
    b = reprice(z, r) if len(z['d']) else (0, 0, 0)
    print('HX', k, v['check_day'], '原来对照行', v.get('validate_rows'), '原来r', v.get('r'), '对照日行', len(x['d']), '到期2天以上', len(y['d']), 'r', round(r, 5), '反算价差多', a[0], 'delta 差多', a[1], '买价0', len(z['d']), '反算价差多', b[0], 'delta 差多', b[1], '目标', v.get('targets'), sep='\t')
c = Counter((v.get('validate_rows'), str(v.get('status'))[:6]) for v in st['groups'].values() if (v.get('validate_rows') or 0) < 60 and v.get('validate'))
print('对照行少于 60', sorted(c.items(), key=str))
