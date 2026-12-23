"""阶段 c：其余全部文件。清单层面的矛盾（只看文件名与大小）、日线与分钟 K 线、参考资料、还原的分钟报价、缺口记录与实际文件对照。只读。
结果直接打印（只有计数和位置），另存 res/c_*.parquet 供汇总。"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

OUT = Path('res')
OUT.mkdir(exist_ok=True)
DL = Path('dl')
rows = [(p, int(s), h, u) for p, s, h, u in (ln.rstrip('\n').split('\t') for ln in open(sys.argv[1])) if p != 'path']
size = {p: s for p, s, _, _ in rows}
up = {p: u for p, _, _, u in rows}
con = sqlx.connect()


def head(t):
    print(f'\n## {t}', flush=True)


# ------------------------------------------------ 1. 清单：文件之间互相矛盾
head('清单')
ps, other = [], []
for p, s, h, u in rows:
    q = C.parse(p)
    if q:
        q.update(path=p, size=s, up=u)
        ps.append(q)
    else:
        other.append(p)
C.mark_covered([q for q in ps if q['ext'] == 'parquet'])
con.execute('create table f (path varchar, root varchar, ds varchar, sym varchar, kind varchar, spec varchar, dte int, a int, b int, ext varchar, size bigint, cover varchar, up varchar)')
con.executemany('insert into f values (?,?,?,?,?,?,?,?,?,?,?,?,?)', [(q['path'], q['root'].split('/')[0], q['ds'], q['sym'], q['kind'], q['spec'], q['dte'], q['a'], q['b'], q['ext'], q['size'], q.get('cover'), q['up']) for q in ps]) if len(ps) < 1000 else None
if len(ps) >= 1000:
    import pandas as pd
    df = pd.DataFrame([dict(path=q['path'], root=q['root'].split('/')[0], ds=q['ds'], sym=q['sym'], kind=q['kind'], spec=q['spec'], dte=q['dte'], a=q['a'], b=q['b'], ext=q['ext'], size=q['size'], cover=q.get('cover'), up=q['up']) for q in ps])
    con.execute('insert into f select path, root, ds, sym, kind, spec, dte, a, b, ext, size, cover, up from df')
show(con, '各类文件', "select root, ds, spec, ext, count(*) n, sum(size) / 1e9 gb, count(distinct sym) syms, min(a), max(b), count(*) filter (size = 0) zero, min(up), max(up) from f group by all order by 1, 2, 3, 4", 200)
print('不认识名字的文件', Counter('/'.join(p.split('/')[:3]) if p.startswith('extra/') else '/'.join(p.split('/')[:2]) for p in other).most_common(60))
print('例', [p for p in other if p.startswith(('extra/option', 'partial/', 'remapped/', '_parts/'))][:30])
show(con, '12 月短块每段', "select regexp_extract(path, 'partial/2026-12/([^/]+)/', 1) spec_, regexp_extract(path, '/(\\d{4}-\\d{4})/', 1) seg, ext, count(*) n, count(distinct sym) syms, sum(size) / 1e6 mb, min(up), max(up) from f where root = 'partial' group by all order by 1, 2, 3", 400)
show(con, '被年文件盖住的月文件', "select ds, spec, count(*) n, sum(size) / 1e9 gb, count(distinct sym) syms, min(up), max(up), min(path) from f where cover is not null group by all", 40)
show(con, '被盖住的月文件按上传日', "select ds, up[1:10] d, count(*) n from f where cover is not null group by all order by 1, 2", 60)
con.execute("""create table nd as select n.*, (select count(*) from f p where p.ext = 'parquet' and p.root = n.root and p.sym = n.sym and p.spec = n.spec and p.ds = n.ds and p.a <= n.a and n.b <= p.b) data_same from f n where ext = 'nodata' and size = 0 and false""")
con.execute("""create or replace table nd as select n.path, n.root, n.ds, n.sym, n.kind, n.spec, n.a, n.b, n.up, count(p.path) data_same, min(p.path) p from (select * from f where ext = 'nodata') n
    left join (select * from f where ext = 'parquet') p on p.root = n.root and p.ds = n.ds and p.sym = n.sym and p.spec = n.spec and p.a <= n.a and n.b <= p.b group by all""")
show(con, '同一块既有「无数据」标记又有数据文件', "select root, ds, spec, count(*) n, count(distinct sym) syms, min(path), min(p) from nd where data_same > 0 group by all order by n desc", 40)
con.execute("""create table mon as select root, ds, sym, spec, kind, ym from (select *, unnest(generate_series(0, (b // 100 - a // 100) * 12 + b % 100 - a % 100)) k, a // 100 y0, a % 100 m0 from f where ext = 'parquet' and size > 0)
    select root, ds, sym, spec, kind, k ym where false""") if False else None
con.execute("""create table mon as select distinct root, ds, sym, spec, kind, ((y0 * 12 + m0 - 1 + k) // 12) * 100 + (y0 * 12 + m0 - 1 + k) % 12 + 1 ym from
    (select root, ds, sym, spec, kind, a // 100 y0, a % 100 m0, unnest(generate_series(0, (b // 100 - a // 100) * 12 + b % 100 - a % 100)) k from f where ext = 'parquet' and size > 0 and root = 'extra')""")
show(con, '标「无数据」但同标的同月另一数据集有文件（单月标记）', """select n.ds, n.spec, count(distinct (n.sym, n.a)) sym_months, count(distinct n.sym) syms, string_agg(distinct m.ds, ',') others, min(n.a), max(n.a) from nd n join mon m on m.sym = n.sym and m.ym = n.a and m.ds <> n.ds
    where n.root = 'extra' and n.a = n.b and n.data_same = 0 group by 1, 2 order by 3 desc""", 60)
con.execute("copy (select n.ds, n.spec, n.sym, n.a ym, string_agg(distinct m.ds, ',') others from nd n join mon m on m.sym = n.sym and m.ym = n.a and m.ds <> n.ds where n.root = 'extra' and n.a = n.b and n.data_same = 0 group by all) to 'res/c_nodata.parquet'")
con.execute("copy (select * from f) to 'res/c_files.parquet'")
con.execute("copy mon to 'res/c_mon.parquet'")
show(con, '规格应有的月份中间断开', """with s as (select ds, spec, sym, ym, lead(ym) over (partition by ds, spec, sym order by ym) nx from mon) select ds, spec, count(*) breaks, count(distinct sym) syms, min(sym || ':' || ym || '→' || nx) eg from s
    where (nx // 100 * 12 + nx % 100) - (ym // 100 * 12 + ym % 100) > 1 group by 1, 2 order by 3 desc""", 60)


# ------------------------------------------------ 2. 缺口记录
head('缺口记录')
meta = [p for p in size if p.startswith('_meta/repair/') or p in ('_meta/pool/pool.json', '_meta/ref/ref.json', '_meta/partial/dec.json')] + ['rebuilt/_index.json']
gj = [p for p in size if p.endswith('.gaps.json')]
side = [p for p in size if p.startswith(('rebuilt/', 'remapped/')) and p.endswith('.json')]
got = C.fetch(sorted(set(meta + gj + side)), DL)
print(f'_meta {len(meta)}、.gaps.json {len(gj)}、说明 json {len(side)} 个，下载到 {len(got)} 个')


def load(p):
    return json.loads(Path(got[p][0]).read_text(encoding='utf-8'))


rem = load('_meta/repair/remaining.json')
print('remaining.json', type(rem).__name__, len(rem), {k: str(v)[:60] for k, v in (rem[0] if isinstance(rem, list) else {}).items()})
import pandas as pd
rl = []
for t in rem:
    for d in (t.get('days') or [t.get('date') or t.get('day')]):
        if t.get('rel') and d:
            rl.append(dict(rel=t['rel'], date=int(str(d)[:10].replace('-', '')), why=str(t.get('why') or t.get('kind') or t.get('reason') or '')[:60]))
rm = pd.DataFrame(rl)
con.execute("create table rem as select * from rm")
con.execute("copy rem to 'res/c_remaining.parquet'")
show(con, '整天缺口清单按数据集', "select split_part(rel, '/', 1) ds, why, count(*) n, count(distinct split_part(rel, '/', 2)) syms, count(distinct date) d from rem group by all order by n desc", 40)
gg = []
bad = 0
for p in gj:
    try:
        for g in load(p)['gaps']:
            gg.append(dict(path=p[:-len('.gaps.json')] + '.parquet', date=int(g['date'].replace('-', '')), exp=int(str(g.get('expiration') or '0').replace('-', '')[:8] or 0), strike=float(g['strike']) if g.get('strike') not in (None, '*') else None,
                           cp={'call': 'C', 'put': 'P'}.get(str(g.get('right')).lower(), str(g.get('right'))), why=str(g.get('error') or g.get('reason') or '')[:80]))
    except Exception as e:  # noqa: BLE001
        bad += 1
        print('gaps 读不出', p, str(e)[:100])
gd = pd.DataFrame(gg)
print(f'.gaps.json {len(gj)} 个，{len(gg)} 条，读不出 {bad}；没有对应数据文件的 {len({g["path"] for g in gg if g["path"] not in size})} 个')
if len(gd):
    con.execute('create table gaps as select * from gd')
    con.execute("copy gaps to 'res/c_gaps.parquet'")
    show(con, '损坏跳过的合约·日', "select split_part(path, '/', 2) ds, count(*) n, count(distinct path) files, count(distinct (path, date, exp, strike)) keys, count(*) - count(distinct (path, date, exp, strike, cp)) dup, count(*) filter (strike is null) nostrike, string_agg(distinct cp, ',') from gaps group by 1", 20)
idx = load('rebuilt/_index.json')
print('rebuilt/_index.json', type(idx).__name__, len(idx), str(idx)[:600])

# ------------------------------------------------ 3. 还原的分钟报价、缺口合约·日在官方文件里有没有行
head('还原报价与官方文件')
rb = [p for p in size if p.startswith('rebuilt/option_quote_1m/') and p.endswith('.parquet')]
off = sorted({p for p in ['extra/' + r[len('rebuilt/'):] for r in rb] + [g['path'] for g in gg] if p in size})
print(f'还原文件 {len(rb)}，要对照的官方文件 {len(off)}，{sum(size[p] for p in off) / 1e9:.1f} GB')
eodf = {}
for p in rb:
    q = C.parse(p)
    c = [x for x in ps if x['sym'] == q['sym'] and x['kind'] == 'eod' and x['a'] <= q['a'] <= x['b'] and x['ext'] == 'parquet' and x['root'] == 'extra/' and not x.get('cover')]
    if c:
        eodf[p] = max(c, key=C.rank)['path']
got2 = C.fetch(sorted(set(rb + list(eodf.values()))), DL)
con.execute("create table rq as select replace(filename, 'dl/rebuilt/', '') rel, symbol, date::int date, expiration::int exp, strike, \"right\" cp, ms_of_day ms, bid, ask, bid_size, ask_size from read_parquet(" + lst([got2[p][0] for p in rb]) + ", filename = true, hive_partitioning = false, union_by_name = true)")
con.execute("create table rk as select rel, date, exp, strike, cp, count(*) n, count(distinct ms) nd, min(ms) m0, max(ms) m1, count(*) filter (bid > ask and ask > 0) cr, count(*) filter (ms % 60000 <> 0) og, count(*) filter (ask <= 0) z, arg_max(bid, ms) lb, arg_max(ask, ms) la, 0 offn, null::double eb, null::double ea from rq group by all")
for i in range(0, len(off), 6):
    b = off[i:i + 6]
    g3 = C.fetch(b, DL)
    fs = [g3[p][0] for p in b if p in g3]
    con.execute(f"create or replace temp table o6 as select replace(filename, 'dl/', '') path, date::int date, expiration::int exp, strike, \"right\" cp, count(*) n from read_parquet({lst(fs)}, filename = true, hive_partitioning = false, union_by_name = true) r where (date, expiration, strike) in (select (date, exp, strike) from rk union select (date, exp, strike) from gaps) group by all")
    con.execute("update rk set offn = o.n from o6 o where 'extra/' || rk.rel = o.path and rk.date = o.date and rk.exp = o.exp and rk.strike = o.strike and rk.cp = o.cp")
    con.execute("create table if not exists gp as select gaps.*, 0 offn from gaps; update gp set offn = o.n from o6 o where gp.path = o.path and gp.date = o.date and gp.exp = o.exp and gp.strike = o.strike and (gp.cp = o.cp or gp.cp = 'both')")
    for f in fs:
        Path(f).unlink(missing_ok=True)
for p, e in eodf.items():
    rel = p[len('rebuilt/'):]
    con.execute(f"update rk set eb = e.bid, ea = e.ask from read_parquet('{got2[e][0]}', hive_partitioning = false) e where rk.rel = '{rel}' and rk.date = e.date and rk.exp = e.expiration and rk.strike = e.strike and rk.cp = e.\"right\"")
show(con, '还原的合约·日', "select count(*) cds, count(distinct rel) files, sum(n) nrows, sum(n - nd) dup, sum(cr) crossed, sum(og) offgrid, count(*) filter (offn > 0) official_has_rows, count(*) filter (n not in (391, 406)) odd_n, count(eb) has_eod, count(*) filter (lb = eb and la = ea) eod_eq, count(*) filter (abs(lb + la - eb - ea) / 2 > greatest(0.1, 0.1 * (eb + ea))) eod_far from rk")
show(con, '还原与官方重叠或行数异常', "select rel, date, exp, strike, cp, n, offn, m0, m1 from rk where offn > 0 or n not in (391, 406) or n <> nd", 60)
show(con, '记为损坏跳过、官方文件里却有行', "select split_part(path, '/', 2) ds, count(*) n, count(*) filter (offn > 0) has_rows, count(distinct path) filter (offn > 0) files, sum(offn) from gp group by 1")
show(con, '记为损坏跳过、官方文件里却有行（明细）', "select path, date, exp, strike, cp, offn from gp where offn > 0 order by 1, 2", 60)
con.execute("copy gp to 'res/c_gapcheck.parquet'")
show(con, '缺口合约·日有没有还原', "select count(*) gaps, count(rk.rel) rebuilt from (select distinct path, date, exp, strike, cp from gp where path like '%quote_1m%') g left join rk on 'extra/' || rk.rel = g.path and rk.date = g.date and rk.exp = g.exp and rk.strike = g.strike and (rk.cp = g.cp or g.cp = 'both')")


# ------------------------------------------------ 4. 日线、分钟 K 线、参考资料
head('日线 yf_daily')
yf = [p for p in size if p.startswith('extra/yf_daily/')]
print([(p, size[p]) for p in yf if not re.fullmatch(r'extra/yf_daily/underlying=([^/]+)/\1\.parquet', p)])
g4 = C.fetch([p for p in yf if p.endswith('.parquet')], DL)
con.execute(f"create table y as select regexp_extract(filename, 'underlying=([^/]+)/', 1) sym, parse_filename(filename) fn, date, open, high, low, close, adj, volume from read_parquet({lst([v[0] for v in g4.values()])}, filename = true, hive_partitioning = false, union_by_name = true)")
con.execute("copy y to 'res/c_yf.parquet'")
show(con, '每只', """select sym, count(distinct fn) files, count(*) n, min(date), max(date), count(*) - count(distinct (fn, date)) dup, count(*) filter (high < low - 1e-6) hl, count(*) filter (greatest(open, close) > high * 1.0001 or least(open, close) < low * 0.9999) oc, count(*) filter (least(open, high, low, close) <= 0) neg,
    count(*) filter (open is null or high is null or low is null or close is null or adj is null or volume is null or isnan(close)) nul, count(*) filter (volume = 0) vol0, count(*) filter (volume < 0) voln, count(*) filter (isodow(date) >= 6) weekend, count(*) filter (adj > close * 1.001) adj_gt from y group by 1 order by 1""", 120)
show(con, '同一标的多个文件互相不同', "select a.sym, a.fn, b.fn, count(*) n, count(*) filter (abs(a.close / b.close - 1) > 1e-4) diff from y a join y b on a.sym = b.sym and a.fn < b.fn and a.date = b.date group by all")
show(con, '各只结束日期', "select md, count(*) n, string_agg(sym, ',') from (select sym, max(date) md from y group by 1) group by 1 order by 1", 40)
show(con, '交易日在多数标的有、某只没有', """with d as (select date, count(distinct sym) k from y where date >= '2016-01-01' group by 1 having k > 20), s as (select sym, min(date) a, max(date) b from y group by 1)
    select s.sym, count(*) miss, min(d.date), max(d.date) from s join d on d.date between s.a and s.b left join y on y.sym = s.sym and y.date = d.date where y.sym is null group by 1 order by 2 desc""", 60)
show(con, '只有少数标的有的日子', "select date, count(distinct sym) k, string_agg(sym, ',') from y where date >= '2016-01-01' group by 1 having k <= 20 and date < (select min(m) from (select max(date) m from y group by sym)) order by 1", 40)
show(con, '单日涨跌超过 45%（复权后）', "select sym, date, r from (select sym, fn, date, adj / lag(adj) over (partition by sym, fn order by date) r from y) where (r > 1.45 or r < 0.6) and date >= '2016-01-01' order by date", 80)
head('分钟 K 线 ohlc_1m')
oh = [p for p in size if p.startswith('extra/ohlc_1m/')]
print('文件', len(oh), Counter(p.rsplit('.', 1)[1] for p in oh), '0 字节 parquet', [p for p in oh if p.endswith('.parquet') and size[p] == 0])
g5 = C.fetch([p for p in oh if p.endswith('.parquet')], DL)
con.execute(f"create table k1 as select regexp_extract(filename, 'underlying=([^/]+)/', 1) sym, parse_filename(filename) fn, code, name, time_key tk, open, high, low, close, volume, turnover, change_rate cr, last_close lc from read_parquet({lst([v[0] for v in g5.values()])}, filename = true, hive_partitioning = false, union_by_name = true)")
con.execute("alter table k1 add column ts timestamp; update k1 set ts = try_cast(tk as timestamp)")
show(con, '每年', "select year(ts) y, count(*) n, count(distinct sym) syms, count(distinct fn) files, count(*) filter (ts is null) bad_ts, count(*) filter (high < low - 1e-9) hl, count(*) filter (greatest(open, close) > high + 1e-6 or least(open, close) < low - 1e-6) oc, count(*) filter (least(open, high, low, close) <= 0) neg, count(*) filter (volume < 0) voln, count(*) filter (volume = 0) vol0, count(*) filter (isodow(ts) >= 6) weekend, min(ts::time), max(ts::time) from k1 group by 1 order by 1", 20)
show(con, '每只', "select sym, count(distinct code) codes, min(code), count(*) n, count(*) - count(distinct (sym, ts)) dup, min(ts), max(ts), count(distinct ts::date) d, count(*) filter (volume > 0 and (turnover / volume > high * 1.02 or turnover / volume < low * 0.98)) vwap_out from k1 group by 1 order by 1", 100)
show(con, '文件名年月与内容不符', r"select fn, min(ts), max(ts) from k1 where strftime(ts, '%Y%m')::int not between regexp_extract(fn, '_(\d{6})(-\d{6})?\.', 1)::int and coalesce(nullif(regexp_extract(fn, '-(\d{6})\.', 1), ''), regexp_extract(fn, '_(\d{6})(-\d{6})?\.', 1))::int group by 1", 40)
show(con, '时段分布（判断时区）', "select hour(ts) h, count(*) n, sum(volume) v from k1 where year(ts) >= 2020 group by 1 order by 1", 30)
con.execute("""create table kd as select sym, ts::date date, count(*) n, count(*) filter (ts::time > '09:30:00' and ts::time <= '16:00:00') rn, max(high) filter (ts::time > '09:30:00' and ts::time <= '16:00:00') h, min(low) filter (ts::time > '09:30:00' and ts::time <= '16:00:00') l, max(close) filter (ts::time = '16:00:00') c16, arg_max(close, ts) filter (ts::time > '09:30:00' and ts::time <= '16:00:00') cl,
    arg_min(open, ts) filter (ts::time > '09:30:00') op, sum(volume) v, min(ts::time) t0, max(ts::time) t1, any_value(lc) lc from k1 group by 1, 2""")
con.execute("copy kd to 'res/c_kday.parquet'")
show(con, '每天正常时段根数', "select year(date) y, count(*) d, count(*) filter (rn = 390) full_, count(*) filter (rn = 210) half, count(*) filter (rn not in (390, 210)) other, min(rn), median(rn) from kd group by 1 order by 1", 20)
show(con, '正常时段根数不对的日子（出现标的多的在前）', "select date, count(*) syms, min(rn), max(rn), string_agg(sym, ',')[1:80] from kd where rn not in (390, 210) and year(date) >= 2019 group by 1 order by 2 desc, 1", 60)
show(con, '与 yf_daily 收盘比（比值应是分段常数＝拆股系数）', """with j as (select kd.sym, kd.date, kd.cl / y.close r, kd.h / y.high rh, kd.l / y.low rl from kd join y on y.sym = kd.sym and y.date = kd.date where kd.cl > 0),
    m as (select *, median(r) over (partition by sym order by date rows between 10 preceding and 10 following) m from j) select sym, count(*) d, count(*) filter (abs(r / m - 1) > 0.01) off1, count(*) filter (abs(r / m - 1) > 0.05) off5, count(distinct round(m, 2)) lv, string_agg(distinct round(m, 3)::varchar, ',')[1:60], count(*) filter (abs(rh / m - 1) > 0.02 or abs(rl / m - 1) > 0.02) hl_off from m group by 1 order by 3 desc""", 80)
show(con, '与 yf_daily 差 1% 以上的日子', """with j as (select kd.sym, kd.date, kd.cl / y.close r, kd.rn from kd join y on y.sym = kd.sym and y.date = kd.date where kd.cl > 0), m as (select *, median(r) over (partition by sym order by date rows between 10 preceding and 10 following) m from j)
    select sym, date, r / m - 1 off, rn from m where abs(r / m - 1) > 0.01 order by date, sym""", 120)
show(con, 'yf 有、K 线没有的交易日（2019 起）', "select y.sym, count(*) n, min(y.date), max(y.date) from y join (select sym, min(date) a, max(date) b from kd where rn > 0 group by 1) s using (sym) left join kd on kd.sym = y.sym and kd.date = y.date where y.date between greatest(s.a, '2019-01-01') and s.b and kd.sym is null group by 1 order by 2 desc", 60)
head('参考资料 ref')
rf = [p for p in size if p.startswith('extra/ref/')]
print(Counter('/'.join(p.split('/')[2:-1]) for p in rf))
g6 = C.fetch(rf, DL)
cal = [v[0] for p, v in g6.items() if '/calendar/' in p]
con.execute(f"create table cal as select parse_filename(filename) fn, * exclude (filename) from read_parquet({lst(cal)}, filename = true, union_by_name = true, hive_partitioning = false)")
show(con, '日历', 'select * from cal order by 1, 2', 120)
con.execute("copy cal to 'res/c_cal.parquet'")
ex = [v[0] for p, v in g6.items() if '/expirations/' in p]
con.execute(f"create table xp as select symbol sym, replace(expiration, '-', '')::int exp from read_parquet({lst(ex)}, union_by_name = true, hive_partitioning = false)")
con.execute("copy xp to 'res/c_exp.parquet'")
show(con, '到期日清单', "select count(distinct sym) syms, count(*) n, count(*) - count(distinct (sym, exp)) dup, count(*) filter (isodow(d8(exp)) >= 6) weekend, min(exp), max(exp) from xp")
for p in rf:
    if '/calendar/' not in p and '/expirations/' not in p and p.endswith('.parquet'):
        show(con, p, f"select count(*) n, min(created) a, max(created) b from read_parquet('{g6[p][0]}', hive_partitioning = false)") if False else print(p, size[p], con.execute(f"select count(*) from read_parquet('{g6[p][0]}', hive_partitioning = false)").fetchone(), [c[0] for c in con.execute(f"describe select * from read_parquet('{g6[p][0]}', hive_partitioning = false)").fetchall()][:12])
head('_parts 与其它')
pt = [p for p in size if p.startswith('_parts/')]
g7 = C.fetch(pt, DL)
for p in pt:
    print(p, size[p], up.get(p), con.execute(f"select count(*), min(date), max(date) from read_parquet('{g7[p][0]}', hive_partitioning = false)").fetchone() if p.endswith('.parquet') and size[p] else '')
for p in ('_meta/partial/dec.json', '_meta/ref/ref.json'):
    print(p, json.dumps(load(p), ensure_ascii=False)[:2500])
print('_meta/repair', sorted((p.rsplit('/', 1)[1], size[p]) for p in size if p.startswith('_meta/repair/')))
if '_meta/repair/eod_quote_gaps.json' in got:
    print('eod_quote_gaps', json.dumps(load('_meta/repair/eod_quote_gaps.json'), ensure_ascii=False)[:1500])
json.dump(['c'], open(OUT / 'c.done.json', 'w'))
