"""第三批补数复查：收盘前时点的报价（preclose）、成交汇总（tradeagg）、调整代码找回的整天（remapped）。逐个打开，和官方文件、前后一天对照，只打印计数和比例。
清单默认 b3_files.csv，每行一个补回文件的位置。"""
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import common as C
import rep_s_util as U

con = duckdb.connect()
P = Path(__file__).with_name(sys.argv[1] if len(sys.argv) > 1 else 'b3_files.csv').read_text().split()
got = {}
for i in range(0, len(P), 100):
    got |= {k: v[0] for k, v in C.fetch_path(P[i:i + 100], Path('dl')).items()}
print('要看', len(P), '拿到', len(got), '没有', [p for p in P if p not in got][:5], flush=True)
sym = lambda p: re.search(r'underlying=([^/]+)', p)[1]   # noqa: E731
K = 'expiration, strike, "right"'
ff = lambda p: f"read_parquet('{p}', hive_partitioning = false)"   # noqa: E731


def official(want):
    """{(数据集, 标的, 年月)} → 现在的官方文件；没有这个月的就没有。"""
    left, out = {k: U.cands(*k) for k in want}, {}
    while any(left.values()):
        now = {k: v[0] for k, v in left.items() if v}
        g = {}
        ps = sorted(set(now.values()))
        for i in range(0, len(ps), 100):
            g |= C.fetch_path(ps[i:i + 100], Path('dl'))
        out |= {k: g[p][0] for k, p in now.items() if p in g}
        left = {k: v[1:] for k, v in left.items() if v and k not in out}
    return out


day = lambda f: [r[0] for r in con.execute(f'select distinct date::int from {ff(f)} order by 1').fetchall()]   # noqa: E731
D = {p: day(f) for p, f in got.items()}
nxt = lambda ym: ym + 1 if ym % 100 < 12 else ym + 89   # noqa: E731
prv = lambda ym: ym - 1 if ym % 100 > 1 else ym - 89   # noqa: E731
want = set()
for p, ds in D.items():
    d0 = p.split('/')[1]
    for d in ds:
        want.add((d0, sym(p), d // 100))
        if p.startswith('remapped/'):
            want |= {(d0, sym(p), prv(d // 100))} if d % 100 <= 5 else set()
            want |= {(d0, sym(p), nxt(d // 100))} if d % 100 >= 25 else set()
O = official(want)
print('官方文件', len(O), '/', len(want), flush=True)
c = Counter()
# ---- 收盘前时点
for p in sorted(x for x in got if 'preclose' in x or 'refix' in x or 'unmatched' in x):
    s = sym(p)
    con.execute(f'create or replace temp table q as select date::int d, {K}, bid, ask, quote_time qt, validated v from {ff(got[p])}')
    ym = D[p][0] // 100
    o = O.get(('option_eod', s, ym))
    con.execute(f'create or replace temp table o as select date::int d, {K}, bid, ask, close, volume from {ff(o)} where date::int in (select d from q)')
    for r in con.execute("""with m as (select q.d, q.right x, q.expiration e, q.strike k, q.bid, q.ask, lead(q.bid) over w nb, lead(q.ask) over w na from q where ask > 0 window w as (partition by d, expiration, q.right order by strike)),
        bad as (select d, count(*) filter ((x[1] = 'C' and ask < nb) or (x[1] = 'P' and bid > na)) b from m group by 1),
        z as (select d, count(*) n, count(*) filter (bid = 0 and ask = 0) z from o group by 1),
        t as (select q.d, count(*) hit, count(*) filter (o.bid = 0 and o.ask = 0) fill, count(*) filter (o.volume > 0 and o.close > 0) tr, count(*) filter (o.volume > 0 and o.close between q.bid * 0.8 - 0.05 and q.ask * 1.25 + 0.05) ok from q join o using (d, expiration, strike, "right") group by 1)
        select q.d, count(*), count(*) - count(distinct (q.expiration, q.strike, q.right)), count(*) filter (q.ask > 0), count(*) filter (q.bid > q.ask), count(*) filter (q.bid > 0), min(qt), max(qt), bool_or(v), any_value(z.n), any_value(z.z), any_value(t.fill), any_value(bad.b), any_value(t.tr), any_value(t.ok), median((q.ask - q.bid) / nullif((q.ask + q.bid) / 2, 0))
        from q left join z using (d) left join t using (d) left join bad using (d) group by 1 order by 1""").fetchall():
        print('PC', s, *r[:15], round(r[15], 3) if r[15] is not None else None, sep='\t')
        c['PC'] += 1
    r = con.execute('with d as (select distinct d from q), p as (select d, lag(d) over (order by d) e from d) select count(*), count(*) filter (a.bid = b.bid and a.ask = b.ask) from q a join p on a.d = p.d join q b on b.d = p.e and a.expiration = b.expiration and a.strike = b.strike and a.right = b.right').fetchone()
    print('ST', s, ym, *r, sep='\t')
# ---- 成交汇总
T = defaultdict(list)
for p in sorted(x for x in got if 'tradeagg' in x):
    s, d = sym(p), D[p][0]
    o = O.get(('option_eod', s, d // 100))
    r = con.execute(f"""with t as (select {K}, open, high, low, close, volume v, "count" c from {ff(got[p])}), o as (select {K}, bid, ask, volume v from {ff(o)} where date::int = {d})
        select count(*), count(*) - count(distinct (t.expiration, t.strike, t.right)), count(*) filter (low > least(open, close) or high < greatest(open, close)), count(*) filter (t.v <= 0 or t.c <= 0 or t.c > t.v), sum(t.v)::bigint, count(o.strike), (select sum(v)::bigint from o), (select count(*) from o),
        count(*) filter (o.ask > 0), count(*) filter (o.ask > 0 and t.close between o.bid * 0.7 - 0.1 and o.ask * 1.4 + 0.1) from t left join o using (expiration, strike, "right")""").fetchone()
    print('TA', s, d, *r, sep='\t')
# ---- 调整代码找回的整天
for p in sorted(x for x in got if x.startswith('remapped/')):
    s, ds = sym(p), p.split('/')[1]
    for d in D[p]:
        cols = [x[0] for x in con.execute(f'describe select * from {ff(got[p])}').fetchall()]
        u = 'median(underlying_price)' if 'underlying_price' in cols else 'null'
        bid, ask = ('bid', 'ask') if 'bid' in cols else ('open_interest', 'open_interest')
        a = con.execute(f'select count(*), count(distinct ({K})), count(*) filter ({bid} > {ask} and {ask} > 0), count(*) filter ({ask} > 0), {u} from {ff(got[p])} where date::int = {d}').fetchone()
        out = []
        for side in ('前', '后'):
            fs = [O[k] for k in ((ds, s, d // 100), (ds, s, prv(d // 100) if side == '前' else nxt(d // 100))) if k in O]
            q = None
            for f in fs:
                e = con.execute(f"select {'max' if side == '前' else 'min'}(date::int) from {ff(f)} where date::int {'<' if side == '前' else '>'} {d}").fetchone()[0]
                if e:
                    q = (f, e)
                    break
            if not q:
                out.append((side, None))
                continue
            f, e = q
            o = f'(select {K}, max({bid}) bid, max({ask}) ask from {ff(f)} where date::int = {e} group by all)'
            n, hit, m = con.execute(f"""with a as (select {K}, max({bid}) bid, max({ask}) ask from {ff(got[p])} where date::int = {d} group by all) select (select count(*) from {o}), count(o.strike), median((a.bid + a.ask) / (o.bid + o.ask)) filter (a.bid > 0 and o.bid > 0) from a left join {o} o using ({K})""").fetchone()
            uu = con.execute(f'select {u} from {ff(f)} where date::int = {e}').fetchone()[0] if u != 'null' else None
            here = con.execute(f'select count(*) from {ff(f)} where date::int = {d}').fetchone()[0]
            out.append((side, e, '合约', n, '同合约', hit, '价比', m and round(m, 3), '标的价比', uu and a[4] and round(a[4] / uu, 3), '原文件这天', here))
        x = ''
        if ds == 'option_quote_1m':
            x = con.execute(f"with g as (select {K}, count(*) n, count(distinct ms_of_day) m, count(distinct bid) b, count(*) filter (ask > 0) v from {ff(got[p])} where date::int = {d} group by all) select min(n), max(n), sum(n - m), count(*) filter (v = 0), median(b) from g").fetchone()
        print('RM', ds, s, d, *a[:4], out, x, sep='\t')
