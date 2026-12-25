"""第二批补数复查（给剔除名单用）：Greeks EOD 2019-08-27 等并回官方文件的 528 条；2024-06-21 的 12 只 11 天以上到期的 1 分钟报价（另存）。只打印计数和位置。"""
import csv
from collections import Counter
from datetime import date
from pathlib import Path

import common as C
import rep_s_util as U
import sqlx

con = sqlx.connect()
R = [r for r in csv.DictReader(open(Path(__file__).with_name('b2_greeks.csv')))]
print('要查', len(R))
W = {(r['underlying'], int(r['date'])): 0 for r in R}
miss, bad, c = [], [], Counter()


def newest(ds, keys):
    """按路径取现在的内容（不用旧清单里的哈希，那可能还指向补之前的版本）；宽规格在前，没有就换下一个候选。"""
    left, out = {k: U.cands(ds, k[0], k[1] // 100) for k in keys}, {}
    while any(left.values()):
        now = {k: v[0] for k, v in left.items() if v}
        got = C.fetch_path(sorted(set(now.values())), Path('dl'))
        out |= {k: got[p][0] for k, p in now.items() if p in got}
        left = {k: v[1:] for k, v in left.items() if v and k not in out}
    return out


g = newest('option_greeks_eod', W)
e = newest('option_eod', [k for k in W if k[1] == 20190827])
print('Greeks 文件', len(g), '日线文件', len(e), flush=True)
for k in sorted(W):
    if k not in g:
        miss.append(k)
        continue
    s, d = k
    n, u, z, iv, x, um, un, dl = con.execute(f"""select count(*), count(distinct (expiration, strike, "right")), count(*) filter (underlying_price <= 0), count(*) filter (implied_volatility > 0), count(*) filter (bid > ask and ask > 0), median(underlying_price), count(distinct underlying_price), count(*) filter (abs(delta) > 1.0001) from read_parquet('{g[k]}', hive_partitioning = false) where date::int = {d}""").fetchone()
    p = con.execute(f"select median(underlying_price), count(distinct (expiration, strike, \"right\")) from read_parquet('{g[k]}', hive_partitioning = false) where date::int = (select max(date::int) from read_parquet('{g[k]}', hive_partitioning = false) where date::int < {d})").fetchone()
    q = con.execute(f"select median(underlying_price), count(distinct (expiration, strike, \"right\")) from read_parquet('{g[k]}', hive_partitioning = false) where date::int = (select min(date::int) from read_parquet('{g[k]}', hive_partitioning = false) where date::int > {d})").fetchone()
    en = con.execute(f"select count(distinct (expiration, strike, \"right\")) from read_parquet('{e[k]}', hive_partitioning = false) where date::int = {d}").fetchone()[0] if k in e else None
    r = [um / v for v in (p[0], q[0]) if v and um]
    why = []
    if not n:
        why.append('没有行')
    else:
        near = min([v for v in (p[1], q[1]) if v] or [0])
        if n != u:
            why.append(f'重复 {n - u}')
        if z:
            why.append(f'标的价 0：{z}')
        if x > max(3, 0.02 * n):
            why.append(f'买高于卖 {x}')
        if dl:
            why.append(f'delta 越界 {dl}')
        if iv < 0.3 * n:
            why.append(f'IV 有效 {iv}/{n}')
        if r and min(abs(v - 1) for v in r) > 0.15:
            why.append(f'标的价和前后比 {r[0]:.2f}')
        if near and u < 0.7 * near:
            why.append(f'合约 {u}，前后 {near}')
        if en and u < 0.7 * en:
            why.append(f'合约 {u}，日线 {en}')
    c['好' if not why else '有问题'] += 1
    if why:
        bad.append((s, d, '；'.join(why)))
print(c, '没有文件', len(miss), miss[:20])
for b in bad:
    print('GB', *b, sep='\t')
print('GOOD', ' '.join(f'{s}:{d}' for s, d in sorted(W) if (s, d) not in miss and (s, d) not in {(b[0], b[1]) for b in bad})[:28000])

S = 'BA COST CRWD EWZ MARA NIO PANW SMCI SOFI SQQQ UVXY XBI'.split()
fs = {}
for s in S:
    for pre in (f'refetched/option_quote_1m/underlying={s}/', f'rebuilt/option_quote_1m/underlying={s}/year=2024/', f'extra/option_quote_1m/underlying={s}/year=2024/month=06/', f'extra/option_eod/underlying={s}/year=2024/'):
        for r in C.listing(pre):
            if r[0].endswith('.parquet') and ('20240621' in r[0] or r[0].startswith('extra/')):
                C.KNOWN[r[0]] = (r[1], r[2])
                fs.setdefault(s, []).append(r[0])
C.fetch([p for v in fs.values() for p in v], Path('dl'))
for s in S:
    nw = [p for p in fs[s] if not p.startswith('extra/')]
    old = [p for p in fs[s] if p.startswith('extra/option_quote_1m')]
    eo = max((p for p in fs[s] if p.startswith('extra/option_eod')), key=lambda p: C.rank(C.parse(p)))
    q = 'read_parquet([' + ','.join(f"'dl/{p}'" for p in nw) + '], union_by_name = true, hive_partitioning = false)'
    r = con.execute(f"""with a as (select expiration::int e, strike k, "right" x, count(*) n, count(distinct ms_of_day) nd, count(*) filter (ask > 0) v, count(*) filter (bid > ask and ask > 0) cr, count(distinct hash(bid, ask)) h, min(date::int) d0, max(date::int) d1 from {q} group by all)
        select count(*), min(date_diff('day', date '2024-06-21', strptime(e::varchar, '%Y%m%d')::date)), max(date_diff('day', date '2024-06-21', strptime(e::varchar, '%Y%m%d')::date)), sum(n - nd), min(n), max(n), count(*) filter (v = 0), sum(cr), median(h), min(d0), max(d1) from a""").fetchone()
    con.execute(f'create or replace table nn as select distinct expiration::int e, strike::double k, "right" x from {q}')
    con.execute('create or replace table oo as select distinct expiration::int e, strike::double k, "right" x from read_parquet([' + ','.join(f"'dl/{p}'" for p in old) + "], union_by_name = true, hive_partitioning = false) where date::int = 20240621")
    con.execute(f"""create or replace table ee as select distinct expiration::int e, strike::double k, "right" x from read_parquet('dl/{eo}', hive_partitioning = false) where date::int = 20240621 and date_diff('day', date '2024-06-21', strptime(expiration::int::varchar, '%Y%m%d')::date) between 0 and 45""")
    m = con.execute('select (select count(*) from oo), (select count(*) from nn semi join oo using (e, k, x)), (select count(*) from ee), (select count(*) from ee anti join nn using (e, k, x) anti join oo using (e, k, x))').fetchone()
    print('Q6', s, len(nw), nw[0].replace(nw[0].rsplit('/', 1)[-1], '') + (nw[0].rsplit('/', 1)[-1]), '合约', r[0], '到期天数', r[1], r[2], '重复', r[3], '每合约行数', r[4], r[5], '全 0', r[6], '买高于卖', r[7], '不同报价中位', r[8], '日期', r[9], r[10], '原文件合约', m[0], '重叠', m[1], '日线 45 天内', m[2], '两边都没有', m[3], sep='\t')
