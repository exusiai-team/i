"""重算的 Greeks EOD 复查：逐个打开，和官方文件、补回的收盘报价对照，用自己的公式把价格反算一遍，再和最近的正常日子比 IV。只打印计数和比例。"""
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
P = Path(__file__).with_name('b8_files.csv').read_text().split()
P += [p + '.json' for p in P if 'greekseod_rebuilt' in p]
got = {}
for i in range(0, len(P), 100):
    got |= {k: v[0] for k, v in C.fetch_path(P[i:i + 100], Path('dl')).items()}
print('要看', len(P), '拿到', len(got), '没有', [p for p in P if p not in got][:5], flush=True)
sym = lambda p: re.search(r'underlying=([^/]+)', p)[1]   # noqa: E731
mon = lambda p: int(re.search(r'_(\d{6})(?:_early)?\.parquet', p)[1])   # noqa: E731
ff = lambda p: f"read_parquet('{p}', hive_partitioning = false)"   # noqa: E731
K = 'expiration, strike, "right"'
G = {(sym(p), mon(p)): p for p in got if 'greekseod_rebuilt' in p and p.endswith('.parquet')}
Q = defaultdict(list)
for p in got:
    if 'option_eod/' in p:
        Q[(sym(p), mon(p))].append(got[p])
prv = lambda ym: ym - 1 if ym % 100 > 1 else ym - 89   # noqa: E731
nxt = lambda ym: ym + 1 if ym % 100 < 12 else ym + 89   # noqa: E731
want = {(s, y) for s, m in G for y in (prv(m), m, nxt(m))}
left, off = {k: U.cands('option_greeks_eod', *k) for k in want}, {}
while any(left.values()):
    now = {k: v[0] for k, v in left.items() if v}
    ps, g = sorted(set(now.values())), {}
    for i in range(0, len(ps), 60):
        g |= C.fetch_path(ps[i:i + 60], Path('dl'))
    off |= {k: g[p][0] for k, p in now.items() if p in g}
    left = {k: v[1:] for k, v in left.items() if v and k not in off}
print('官方文件', len(off), '/', len(want), flush=True)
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


ATM = "strike between 0.9 * underlying_price and 1.1 * underlying_price and implied_volatility > 0 and (strptime(expiration::varchar, '%Y%m%d')::date - strptime(date::varchar, '%Y%m%d')::date) between 15 and 75"
tot = Counter()
for (s, m), p in sorted(G.items()):
    try:
        J = json.load(open(got[p + '.json']))
        con.execute(f"create or replace temp table g as select date::int d, * from {ff(got[p])}")
        con.execute(f"create or replace temp table o as select date::int d, * from {ff(off[(s, m)])} where date::int // 100 = {m}")
        con.execute('create or replace temp table q as ' + ' union '.join(f'select date::int d, expiration::int expiration, strike::double strike, "right"::varchar r, max(bid) bid, max(ask) ask from {ff(f)} where ask > 0 group by all' for f in Q[(s, m)]))
        nul = [c for c in COLS if con.execute(f'select count("{c}") from g').fetchone()[0] == 0]
        nb = con.execute('select count(*) filter (bid = 0 and ask > 0), count(*) filter (bid = 0 and ask > 0 and implied_volatility > 0), count(*) filter (bid > 0), count(*) filter (bid > 0 and implied_volatility > 0) from o').fetchone()
        print('GF', s, m, J['check_day'], J['r'], '没收的列', nul, 'IV', J['validate']['implied_volatility'], 'delta', J['validate']['delta'], '官方 bid=0', *nb, '买价大于0对照行', str(J.get('model'))[:10], J.get('check_month'), J.get('r_source'), sep='\t')
        nm = {}
        for y in (prv(m), m, nxt(m)):
            if (s, y) in off:
                nm |= {d: (a, u) for d, a, u, n in con.execute(f'select date::int, median(implied_volatility), max(underlying_price), count(*) from {ff(off[(s, y)])} where date::int // 100 = {y} and bid > 0 and {ATM} group by 1').fetchall() if n >= 6}
        for d, n, u0, u1, dup, i0, i1, sg, iv0 in con.execute(f"""select d, count(*), min(underlying_price), max(underlying_price), count(*) - count(distinct ({K})), min(implied_volatility), max(implied_volatility),
                count(*) filter (("right"[1] = 'C' and (delta < -1e-9 or delta > 1.000001)) or ("right"[1] = 'P' and (delta > 1e-9 or delta < -1.000001)) or gamma < 0 or vega < 0), count(*) filter (implied_volatility is null or implied_volatility <= 0.0002 or implied_volatility > 9.99) from g group by 1 order by 1""").fetchall():
            z = con.execute(f"""select count(*), count(*) filter (o.bid = 0 and o.ask = 0), count(*) filter (o.bid = 0 and o.ask = 0 and q.ask > 0), count(*) filter (o.bid = 0 and o.ask = 0 and q.ask > 0 and q.bid = 0),
                    count(*) filter (g.d is not null and not (o.bid = 0 and o.ask = 0)), min(o.underlying_price), max(o.underlying_price), count(*) filter (g.d is not null and (abs(g.bid - q.bid) > 0.0001 or abs(g.ask - q.ask) > 0.0001 or q.d is null)), count(*) filter (o.implied_volatility > 0)
                from (select * from o where d = {d}) o left join q on q.d = o.d and q.expiration = o.expiration::int and q.strike = o.strike::double and q.r = o."right"::varchar
                left join g on g.d = o.d and g.expiration::int = o.expiration::int and g.strike::double = o.strike::double and g."right"::varchar = o."right"::varchar""").fetchone()
            x = con.execute(f'select d, expiration, strike, "right"::varchar r, bid, ask, underlying_price s, implied_volatility iv, delta from g where d = {d} and implied_volatility is not null').fetchnumpy()
            rb = reprice(x, J['r']) if len(x['d']) else (0, 0, 0)
            pc = con.execute(f"""select median(abs(a.implied_volatility - b.implied_volatility)), count(*) from g a join g b on a.d = b.d and a.expiration = b.expiration and a.strike = b.strike and a."right"[1] = 'C' and b."right"[1] = 'P'
                where a.d = {d} and a.strike between 0.95 * a.underlying_price and 1.05 * a.underlying_price""").fetchone()
            at = con.execute(f'select median(implied_volatility), count(*) from g where d = {d} and {ATM}').fetchone()
            par = con.execute(f"""select median(((a.bid + a.ask) / 2 - (b.bid + b.ask) / 2 + a.strike * exp(-({J['r']}) * dt / 365)) / a.underlying_price) from (select *, strptime(expiration::varchar, '%Y%m%d')::date - strptime(date::varchar, '%Y%m%d')::date dt from g where d = {d}) a
                join g b on a.d = b.d and a.expiration = b.expiration and a.strike = b.strike and a."right"[1] = 'C' and b."right"[1] = 'P' where dt between 1 and 45 and a.strike between 0.95 * a.underlying_price and 1.05 * a.underlying_price""").fetchone()[0]
            e = min((k for k in nm if k != d), key=lambda k: abs((ymd(k) - ymd(d)).days), default=None)
            f = lambda v: 'None' if v is None else f'{v:.4f}'   # noqa: E731
            print('GK', s, d, *z[:4], n, dup, z[4], z[7], z[8], f(u0), f(u1), f(z[5]), f(z[6]), f(i0), f(i1), sg, iv0, *rb, f(pc[0]), pc[1], f(at[0]), at[1], e, *(map(f, nm[e]) if e else ('', '')), f(par), sep='\t')
            tot['天'] += 1
            tot['行'] += n
    except Exception as ex:   # noqa: BLE001
        print('出错', s, m, type(ex).__name__, str(ex)[:200])
        tot['出错'] += 1
print(tot)
x = json.load(open(C.fetch_path(['_meta/repair/phase_p_progress.json'], Path('dl'))['_meta/repair/phase_p_progress.json'][0]))
for t in ('refix', 'refix2'):
    for k in ('MXEA|202105', 'MXEF|202109', 'XSP|202101', 'GME|202102', 'NAV|202107', 'XND|202406'):
        if k in x.get(t, {}):
            print('RX', t, k, json.dumps(x[t][k], ensure_ascii=False)[:700], sep='\t')
print('第三批', x.get('done'), {k: v for k, v in x.items() if k.startswith('redo')})
g = C.fetch_path(['_meta/repair/greeks_rebuild_progress.json'], Path('dl'))
st = json.load(open(next(iter(g.values()))[0]))
print('进度', st.get('done'), st.get('model'), '出错', st.get('errs'), Counter(re.sub(r'\d+', '#', str(v.get('status')))[:40] for v in st['groups'].values()).most_common())
for k, v in st['groups'].items():
    if not str(v.get('status')).startswith('已重算'):
        print('GX', k, v.get('targets'), v.get('status'), (v.get('validate') or {}).get('implied_volatility'), (v.get('validate') or {}).get('delta'), sep='\t')
