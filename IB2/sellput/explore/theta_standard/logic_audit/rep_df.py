"""调整日（拆股、分拆、特别分红）前后的持仓量：第一天是不是全用调整前的行权价，第二天是不是新旧两套各记一遍（合计翻倍）。逐标的·日打开原文件核实。只读，只打印计数、日期与标的。"""
import re
import time
from collections import defaultdict
from pathlib import Path

import common as C
from report_util import db, show
from sqlx import lst

t0 = time.time()
con = db()
con.execute("set preserve_insertion_order=false; set temp_directory='ddtmp'")
cand = con.execute("select sym, date from bday_x where only_o >= 10 and only_o > 0.2 * (only_o + coalesce(both_eo, 0)) and date < 20261201").fetchall()
print('候选标的·日', len(cand))
need = defaultdict(set)
for s, d in cand:
    need[(s, d // 10000)].add(d)
ps = []
for ln in open(next(Path('prev').rglob('listing.tsv'))):
    p, z, h, _ = ln.rstrip('\n').split('\t')
    if p.startswith('extra/') and ('option_oi/' in p or 'option_eod/' in p):
        q = C.parse(p)
        if q and q['ext'] == 'parquet':
            q.update(path=p, size=int(z))
            ps.append(q)
C.mark_covered(ps)
by = defaultdict(list)
for q in ps:
    if not q['cover']:
        by[(q['sym'], q['kind'])].append(q)
jobs = []
for (s, y), ds in need.items():
    fs = []
    lo, hi = min(ds) // 100, max(ds) // 100
    lo = lo - 1 if lo % 100 > 1 else lo - 89
    hi = hi + 1 if hi % 100 < 12 else hi + 89
    for k in ('eod', 'oi'):
        c = [q for q in by[(s, k)] if q['a'] <= hi and q['b'] >= lo]
        if c:
            top = max(C.rank(q) for q in c)
            fs += [q for q in c if C.rank(q) == top]
    jobs.append((s, y, sorted(ds), fs))
print('标的·年', len(jobs), '文件', sum(len(j[3]) for j in jobs), sum(q['size'] for j in jobs for q in j[3]) / 1e9, 'GB')
con.execute('create table r (sym varchar, date int, neod int, noi int, hit int, un int, un_prev_eod int, un_next_eod int, un_prev_oi int, un_same int, oi_hit bigint, oi_un bigint, oi_prev bigint)')
i = 0
while i < len(jobs):
    b, z = [], 0
    while i < len(jobs) and (not b or z < 1.5e9 and len(b) < 40):
        b.append(jobs[i])
        z += sum(q['size'] for q in jobs[i][3])
        i += 1
    g = C.fetch_path(sorted({q['path'] for j in b for q in j[3]}), Path('dl'))
    for s, y, ds, fs in b:
        e = [g[q['path']][0] for q in fs if q['kind'] == 'eod' and q['path'] in g]
        o = [g[q['path']][0] for q in fs if q['kind'] == 'oi' and q['path'] in g]
        if not e or not o:
            print('缺文件', s, y, len(e), len(o))
            continue
        sel = 'select distinct date::int date, expiration::int exp, strike, "right" cp'
        rp = lambda x: f'read_parquet({lst(x)}, union_by_name = true, hive_partitioning = false)'   # noqa: E731
        con.execute(f"create or replace temp table e as {sel} from {rp(e)}")
        con.execute(f'create or replace temp table o as {sel}, max(open_interest)::bigint oi from {rp(o)} group by all')
        con.execute('create or replace temp table x as select date, lag(date) over (order by date) p, lead(date) over (order by date) n from (select distinct date from e)')
        con.execute(f"""insert into r select '{s}', o.date, (select count(*) from e e0 where e0.date = o.date and e0.exp > o.date), count(*), count(e.date), count(*) filter (e.date is null), count(ep.date) filter (e.date is null), count(en.date) filter (e.date is null),
            count(op.date) filter (e.date is null), count(*) filter (e.date is null and op.oi = o.oi), sum(o.oi) filter (e.date is not null), sum(o.oi) filter (e.date is null), sum(op.oi) filter (e.date is null)
            from o join x using (date) left join e on e.date = o.date and e.exp = o.exp and e.strike = o.strike and e.cp = o.cp left join e ep on ep.date = x.p and ep.exp = o.exp and ep.strike = o.strike and ep.cp = o.cp
            left join e en on en.date = x.n and en.exp = o.exp and en.strike = o.strike and en.cp = o.cp left join o op on op.date = x.p and op.exp = o.exp and op.strike = o.strike and op.cp = o.cp
            where o.exp > o.date and o.date in ({','.join(map(str, ds))}) group by o.date""")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
    print(i, '/', len(jobs), f'{(time.time() - t0) / 60:.1f} 分', flush=True)
    if time.time() - t0 > 50 * 60:
        print('时间用完')
        break
# 12 月的短块
rows = [x[0] for x in C.listing('partial/2026-12/') if '/pool2' not in x[0] and x[0].endswith('.parquet')]


def dec(ds):
    ps, g = [p for p in rows if f'/{ds}/' in p], {}
    for j in range(0, len(ps), 500):
        g.update(C.fetch(ps[j:j + 500], Path('dl')))
    return f"read_parquet({lst([v[0] for v in g.values()])}, union_by_name = true, hive_partitioning = false, filename = true)"


SEL = """select distinct regexp_extract(filename, 'underlying=([^/]+)/', 1) sym, date::int date, expiration::int exp, strike, "right" cp"""
con.execute(f"create or replace table e9 as {SEL} from {dec('option_eod')}")
con.execute(f"create or replace table o9 as {SEL}, max(open_interest)::bigint oi from {dec('option_oi')} group by all")
con.execute('create or replace table x9 as select date, lag(date) over (order by date) p, lead(date) over (order by date) n from (select distinct date from e9)')
con.execute("""insert into r select * from (select o.sym, o.date, any_value(z.k) neod, count(*) noi, count(e.date) hit, count(*) filter (e.date is null) un, count(ep.date) filter (e.date is null), count(en.date) filter (e.date is null),
    count(op.date) filter (e.date is null), count(*) filter (e.date is null and op.oi = o.oi), sum(o.oi) filter (e.date is not null), sum(o.oi) filter (e.date is null), sum(op.oi) filter (e.date is null)
    from o9 o join x9 x using (date) left join (select sym, date, count(*) k from e9 where exp > date group by all) z on z.sym = o.sym and z.date = o.date left join e9 e on e.sym = o.sym and e.date = o.date and e.exp = o.exp and e.strike = o.strike and e.cp = o.cp
    left join e9 ep on ep.sym = o.sym and ep.date = x.p and ep.exp = o.exp and ep.strike = o.strike and ep.cp = o.cp left join e9 en on en.sym = o.sym and en.date = x.n and en.exp = o.exp and en.strike = o.strike and en.cp = o.cp
    left join o9 op on op.sym = o.sym and op.date = x.p and op.exp = o.exp and op.strike = o.strike and op.cp = o.cp where o.exp > o.date group by o.sym, o.date) where un >= 10 and un > 0.1 * noi""")
con.execute("""create table c as select *, case when un < 10 then '到期造成' when hit < 0.2 * noi and un_prev_eod >= 0.7 * un then '1 全是旧行权价' when un_prev_eod < 0.3 * un and un_prev_oi >= 0.7 * un and un_next_eod < 0.3 * un and hit >= 0.2 * noi then '2 新旧两套'
    when un_next_eod >= 0.5 * un then '3 日线少合约' when un_prev_eod >= 0.7 * un and un_next_eod < 0.3 * un then '5 旧行权价有持仓、新行权价另有行' else '4 其它' end k from r""")
show(con, '分类', "select k, count(*) n, count(distinct sym) syms, sum(un)::bigint un, sum(oi_un)::bigint oi_un, sum(oi_hit)::bigint oi_hit, avg(un_same * 1.0 / nullif(un, 0)) same from c group by 1 order by 1")
show(con, '按年', "select date // 10000 y, k, count(*) n from c group by all order by 1, 2", 60)
show(con, '其它的例子', "select * from c where k = '4 其它' order by date desc", 60)
show(con, '2026-11-01 以后逐个', "select * from c where date >= 20261101 and un >= 10 order by date, sym", 90)
print('\n### 清单')
for k, s in con.execute("select k[1:1], string_agg(sym || ':' || date || ':' || un || ':' || hit || ':' || coalesce(oi_un, 0) || ':' || coalesce(oi_hit, 0) || ':' || neod, ' ' order by sym, date) from c where k[1:1] in ('1', '2', '3', '4', '5') group by 1 order by 1").fetchall():
    w = s.split(' ')
    for j in range(0, len(w), 25):
        print('J', k, ' '.join(w[j:j + 25]))
