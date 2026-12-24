"""合约数明显比前后几天少的标的·日，逐个打开文件：前一天和后一天都有、当天没有的合约有多少。拆股、分拆后旧合约换代码的不会算进来。只打印计数。"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import rep_s_util as U
from report_util import db

con = db()
W = defaultdict(list)
for ds, t in (('option_eod', 'bday_eod'), ('option_oi', 'bday_oi'), ('option_greeks_eod', 'bday_gk')):
    for s, d, p, q, n, a, b in con.execute(f"""with o as (select sym, date, max(n) n from {t} where src = 'extra' and n > 0 and date not in (20160730, 20160924, 20170429, 20190202) group by 1, 2), a as (select *, median(n) over (partition by sym order by date rows between 5 preceding and 1 preceding) m, median(n) over (partition by sym order by date rows between 1 following and 5 following) k,
        lag(n) over w p0, lead(n) over w q0, lag(date) over w pd, lead(date) over w nd from o window w as (partition by sym order by date))
        select sym, date, pd, nd, n, p0, q0 from a where least(m, k) >= 15 and n < 0.85 * least(p0, q0) and pd is not null and nd is not null order by date, sym""").fetchall():
        W[(ds, s)].append((d, p, q, n, a, b))
print('标的', len(W), '标的·日', sum(map(len, W.values())), {k: sum(len(v) for x, v in W.items() if x[0] == k) for k in ('option_eod', 'option_oi', 'option_greeks_eod')}, flush=True)
want = {(ds, s, m): (ds, s, m) for (ds, s), v in W.items() for r in v for m in {x // 100 for x in r[:3]}}
G = U.grab(want, 'dl')
print('文件', len(set(G.values())), '没拿到的月', len(want) - len(G), flush=True)


def one(k):
    ds, s = k
    c, out = duckdb.connect(), []
    for d, p, q, n, a, b in W[k]:
        fs = sorted({str(G[(ds, s, x // 100)]) for x in (d, p, q) if (ds, s, x // 100) in G})
        if not fs:
            out.append((ds, s, d, '没有文件'))
            continue
        r = c.execute(f"""with z as (select distinct date::int d, expiration::int e, strike k, "right" x from read_parquet([{','.join("'" + f + "'" for f in fs)}], union_by_name = true, hive_partitioning = false) where date::int in ({p}, {d}, {q}))
            select count(*) filter (hp and hq and e > {d}), count(*) filter (hp and hq and e > {d} and not hd), count(*) filter (hd) from (select e, k, x, bool_or(d = {p}) hp, bool_or(d = {d}) hd, bool_or(d = {q}) hq from z group by all)""").fetchone()
        out.append((ds, s, d, *r, n, a, b))
    return out


with ThreadPoolExecutor(8) as ex:
    R = [r for v in ex.map(one, list(W)) for r in v]
bad = [r for r in R if r[3] == '没有文件' or (r[4] >= 5 and r[4] >= 0.1 * r[3])]
print('真的少了合约', len(bad), '其余是到期或换代码', len(R) - len(bad))
for r in sorted(bad, key=lambda r: (r[0], r[2], r[1])):
    print('BL', *r, sep='\t')
