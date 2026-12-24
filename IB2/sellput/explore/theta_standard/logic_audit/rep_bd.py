"""补回来的数据逐个打开复查（给剔除名单用）。rebuilt/ 的收盘报价、成交汇总、2022-02-22 上午，refetched/、remapped/ 里新来的。只打印计数。"""
import re
from collections import Counter
from pathlib import Path

import common as C
import sqlx
from report_util import show

con = sqlx.connect()
ls = [r for p in ('rebuilt/', 'refetched/', 'remapped/') for r in C.listing(p) if r[0].endswith('.parquet') and '_quarantine' not in r[0]]
k = lambda p: p.split('/')[0] + '/' + p.split('/')[1] + ' ' + re.sub(r'^[^_]+_', '', re.sub(r'\d{6,8}(-\d{6})?', 'D', p.rsplit('/', 1)[-1])).replace('.parquet', '')   # noqa: E731
print('文件', len(ls), f'{sum(r[1] for r in ls) / 1e6:.0f} MB')
c, b = Counter(), Counter()
for r in ls:
    c[k(r[0])[:70]] += 1
    b[k(r[0])[:70]] += r[1]
for a, n in c.most_common(60):
    print(a, n, f'{b[a] / 1e6:.1f} MB', sep='\t')
for r in ls:
    C.KNOWN[r[0]] = (r[1], r[2])
ps = [r[0] for r in ls if 'closequote' in r[0] or 'tradeagg' in r[0] or r[0].startswith('refetched/') or ('20220222' in r[0]) or ('SQQQ' in r[0] and '202201' in r[0])]
for i in range(0, len(ps), 200):
    C.fetch(ps[i:i + 200], Path('dl'))
have = [p for p in ps if Path('dl', p).exists()]
print('要看', len(ps), '拿到', len(have))
rd = lambda fs: 'read_parquet([' + ','.join(f"'dl/{f}'" for f in fs) + '], union_by_name = true, hive_partitioning = false, filename = true)'   # noqa: E731
SY = "regexp_extract(filename, 'underlying=([^/]+)', 1)"
cq = [p for p in have if 'closequote' in p]
con.execute(f"create table q as select {SY} sym, date::int d, expiration::int e, strike k, \"right\" x, bid, ask, quote_time qt from {rd(cq)}")
con.execute('create table m as select sym, d, e, x, k, bid, ask, lead(bid) over w nb, lead(ask) over w na from q where ask > 0 window w as (partition by sym, d, e, x order by k)')
show(con, '收盘报价：总', "select count(*) n, count(distinct (sym, d)) sd, count(*) - count(distinct (sym, d, e, k, x)) dup, count(*) filter (ask > 0) quoted, count(*) filter (bid > ask and ask > 0) crossed, count(*) filter (e < d) expired from q")
show(con, '收盘报价：行权价顺序矛盾（低行权价看涨的卖价小于高行权价看涨的买价；看跌反过来）', "select sym, count(*) n, count(*) filter ((x[1] = 'C' and ask < nb) or (x[1] = 'P' and bid > na)) bad from m group by 1 order by bad desc", 12)
print('\n### CQ 标的 日期 行数 有报价 买高于卖 时点')
for r in con.execute("select sym, d, count(*), count(*) filter (ask > 0), count(*) filter (bid > ask and ask > 0), min(qt) || case when min(qt) <> max(qt) then '~' || max(qt) else '' end from q group by 1, 2 order by 1, 2").fetchall():
    if not (r[0] in ('SPX', 'SPXW', 'VIX') and r[1] < 20220101):
        print('CQ', *r)
ta = [p for p in have if 'tradeagg' in p]
if ta:
    print('成交汇总的列', [x[0] for x in con.execute(f'describe select * from {rd(ta[:1])}').fetchall()])
    con.execute(f"create table t as select {SY} sym, date::int d, * exclude (date) from {rd(ta)}")
    show(con, '成交汇总', 'select d, count(distinct sym) syms, count(*) n, sum(volume)::bigint vol, sum("count")::bigint c, count(*) - count(distinct (sym, expiration, strike, "right")) dup, count(*) filter (low > least(open, close) or high < greatest(open, close) or low > high) bad, count(*) filter (volume <= 0 or low <= 0) nonpos from t group by 1 order by 1')
    for r in con.execute("select d, string_agg(distinct sym, ',' order by sym) from t group by 1").fetchall():
        for i in range(0, len(r[1]), 3000):
            print('TA', r[0], r[1][i:i + 3000])
for lab, fs in (('2022-02-22', [p for p in have if '20220222' in p and 'quote_1m' in p]), ('SQQQ 2022-01', [p for p in have if 'SQQQ' in p and '202201' in p and 'quote_1m' in p])):
    print(lab, len(fs), [f.rsplit('/', 1)[-1] for f in fs][:4])
    if fs:
        show(con, lab, f"""with a as (select {SY} sym, date::int d, expiration, strike, "right" x, count(*) n, count(distinct ms_of_day) nd, count(*) filter (ask > 0) v, count(*) filter (ask > 0 and ms_of_day < 41760000) am, count(*) filter (ms_of_day < 41760000) amn, count(*) filter (bid > ask and ask > 0) cr, count(distinct hash(bid, ask)) k, min(ms_of_day) m0, max(ms_of_day) m1 from {rd(fs)} group by all)
            select sym, d, count(*) cds, min(n), max(n), sum(n - nd) dup, count(*) filter (v = 0) zero, count(*) filter (am < 0.9 * amn) am_gap, sum(cr) crossed, median(k) vals, min(m0) // 60000 m0, max(m1) // 60000 m1 from a group by 1, 2 order by 1, 2""")
rf = [p for p in have if p.startswith('refetched/')]
print('refetched', [p.rsplit('/', 1)[-1] for p in rf][:20])
