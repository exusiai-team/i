"""剩下的小文件逐个读：重压登记、扩池抽样日成交额、利率表数值；以及全 bucket 内容相同、名字不同的文件。只读，只打印计数与位置。"""
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()
rows = C.listing()
size = {r[0]: int(r[1] or 0) for r in rows}
h = {r[0]: r[2] for r in rows}
print('文件', len(rows), '字节', sum(size.values()))
by = defaultdict(list)
for p in size:
    if h[p] and size[p] > 0:
        by[h[p]].append(p)
dup = [v for v in by.values() if len(v) > 1]
print('内容哈希相同的组', len(dup), '涉及文件', sum(map(len, dup)))
kinds = Counter()
bad = []
for v in dup:
    k = tuple(sorted({p.rsplit('.', 1)[1] for p in v}))
    ps = [C.parse(p) for p in v]
    if all(ps) and all(q['ext'] == 'parquet' for q in ps):
        same_sym = len({q['sym'] for q in ps}) == 1
        same_m = len({(q['a'], q['b']) for q in ps}) == 1
        same_kind = len({q['kind'] for q in ps}) == 1
        kinds[('parquet', '同标的' if same_sym else '不同标的', '同月' if same_m else '不同月', '同类' if same_kind else '不同类')] += 1
        if not (same_sym and same_m):
            bad.append(v)
    else:
        kinds[k] += 1
print(kinds)
for v in bad[:60]:
    print('同内容不同名', size[v[0]], v[:4])
# 重压登记
z = [p for p in size if p.startswith('_meta/zstd3/')]
DL = Path('dl')
reg, lines, badl, intent = {}, 0, 0, Counter()
for i in range(0, len(z), 500):
    g = C.fetch(z[i:i + 500], DL)
    for p, v in g.items():
        t = Path(v[0]).read_text(errors='replace')
        intent[re.sub(r'\d+', '#', p.split('/')[-1])[:40]] += 1
        for ln in t.splitlines():
            a = ln.split('\t')
            lines += 1
            if len(a) != 2:
                badl += 1
                continue
            reg[a[0]] = a[1]
        Path(v[0]).unlink(missing_ok=True)
print('重压登记文件', len(z), '行', lines, '格式不对', badl, '不同路径', len(reg), intent.most_common(8))
ex = {p[len('extra/'):]: p for p in size if p.startswith('extra/')}
gone = [k for k in reg if k not in ex and k not in size]
still = [k for k in reg if (k in ex and h[ex[k]] == reg[k])]
print('登记过、远端已不在', len(gone), gone[:5], '；仍是登记时的内容（还没重压）', len(still), sum(size[ex[k]] for k in still) / 1e9, 'GB')
print('不在的按数据集', Counter(k.split('/')[0] + ' ' + k.rsplit('.', 1)[-1] for k in gone).most_common(12))
# 扩池抽样日
pl = [p for p in size if p.startswith('_meta/pool/')]
g = C.fetch(pl, DL)
pool = None
for p in sorted(pl):
    d = json.load(open(g[p][0]))
    if p.endswith('pool.json'):
        pool = d
        print(p, type(d).__name__, {k: (len(v) if hasattr(v, '__len__') else v) for k, v in (d.items() if isinstance(d, dict) else [('n', d)])})
    else:
        body = next((v for v in d.values() if isinstance(v, dict) and len(v) > 50), d) if isinstance(d, dict) else d
        vals = [x for x in (body.values() if isinstance(body, dict) else body) if isinstance(x, (int, float))]
        print(p, size[p], '代码', len(body), '负值', sum(x < 0 for x in vals), '合计', round(sum(vals) / 1e9, 2) if vals else str(d)[:80])
if isinstance(pool, dict):
    names = next((v for k, v in pool.items() if isinstance(v, (list, dict)) and len(v) > 900), [])
    names = {x if isinstance(x, str) else x.get('sym') or x.get('symbol') for x in names}
    have = {m[1] for p in size if (m := re.match(r'(?:extra|partial)/option_eod/underlying=([^/]+)/', p) or re.match(r'partial/[^/]+/option_eod/underlying=([^/]+)/', p))}
    print('名单', len(names), '有日线目录', len(have), '名单里没有目录', sorted(names - have)[:40], '有目录不在名单', len(have - names), sorted(have - names)[:120])
# 利率
rf = sorted(p for p in size if p.startswith('extra/ref/rate/'))
g = C.fetch(rf, DL)
con.execute(f"create table r as select regexp_extract(filename, '([^/]+)_rate_eod', 1) k, created, rate from read_parquet({lst([v[0] for v in g.values()])}, filename = true, hive_partitioning = false)")
print(con.execute('select * from r limit 3').fetchall())
show(con, '利率：每条', "select k, count(*) n, count(distinct created) nd, min(created) a, max(created) b, min(rate) lo, max(rate) hi, count(*) filter (rate is null or rate <= 0) bad from r group by 1 order by 1")
show(con, '利率：各条日期集合是否相同', "select created, count(distinct k) c from r group by 1 having c < (select count(distinct k) from r) order by 1", 40)
show(con, '利率：单日变动最大', "select k, created, rate, rate - lag(rate) over (partition by k order by created) d from r qualify abs(d) >= 0.4 order by abs(d) desc", 40)
show(con, '利率：周末或缺日', "select count(distinct created) filter (isodow(created::varchar[1:10]::date) >= 6) weekend, count(distinct created) n from r")
show(con, '利率：年均', "select year(created::varchar[1:10]::date) y, k, avg(rate) from r group by all order by 2, 1", 60)
