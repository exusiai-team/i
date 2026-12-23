"""分钟 K 线里价格 ≤ 0、开收盘越出高低的行在哪；损坏跳过而没还原的合约·日明细；到期日清单与实际到期日。只读。"""
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()
for t in ('c_gapcheck', 'c_exp'):
    fs = [str(p) for p in Path('prev').rglob(f'{t}.parquet')]
    con.execute(f"create view {t} as select * from read_parquet({fs[-1:]})")
rows = C.listing('extra/ohlc_1m/')
g = C.fetch([p for p, *_ in rows if p.endswith('.parquet')], Path('dl'))
con.execute(f"create view k as select regexp_extract(filename, 'underlying=([^/]+)/', 1) sym, try_cast(time_key as timestamp) ts, open, high, low, close, volume, turnover, last_close from read_parquet({lst([v[0] for v in g.values()])}, filename = true, hive_partitioning = false, union_by_name = true)")
show(con, '价格 ≤ 0', "select sym, ts::date d, count(*) n, min(ts::time), max(ts::time), count(*) filter (open <= 0) o, count(*) filter (high <= 0) h, count(*) filter (low <= 0) l, count(*) filter (close <= 0) c, sum(volume) v from k where least(open, high, low, close) <= 0 group by all order by 2, 1", 60)
show(con, '开收盘越出高低', "select year(ts) y, sym, count(*) n, count(distinct ts::date) d, max(greatest(greatest(open, close) / high, low / least(open, close)) - 1) mx, min(ts::date), count(*) filter (ts::time between '09:31:00' and '16:00:00') rth from k where low > 0 and (greatest(open, close) > high + 1e-6 or least(open, close) < low - 1e-6) group by all order by 3 desc", 80)
show(con, '越界最集中的日子', "select ts::date d, count(*) n, count(distinct sym) syms, min(ts::time), max(ts::time), string_agg(distinct sym, ',')[1:80] from k where low > 0 and (greatest(open, close) > high + 1e-6 or least(open, close) < low - 1e-6) group by 1 order by 2 desc", 30)
show(con, '一分钟内涨跌超过 20% 又回来', """with a as (select sym, ts, close, lag(close) over w p, lead(close) over w q, volume from k where close > 0 window w as (partition by sym order by ts)) select sym, count(*) n, count(distinct ts::date) d, min(ts), max(ts), max(greatest(close / p, p / close)) mx from a where (close > 1.2 * p and close > 1.2 * q) or (close < p / 1.2 and close < q / 1.2) group by 1 order by 2 desc""", 60)
show(con, '高低价离前后收盘 30% 以上（尖刺）', """with a as (select sym, ts, high, low, close, volume, lag(close) over w p, lead(close) over w q from k where close > 0 and low > 0 window w as (partition by sym order by ts)) select sym, count(*) n, count(distinct ts::date) d, min(ts), max(ts), count(*) filter (ts::time between '09:31:00' and '16:00:00') rth from a where high > 1.3 * greatest(p, q, close) or low < least(p, q, close) / 1.3 group by 1 order by 2 desc""", 60)
show(con, '缺口合约·日没有还原的', """select path, date, exp, strike, cp from (select distinct path, date, exp, strike, cp from c_gapcheck where path like '%quote_1m%') g where not exists (select 1 from read_parquet('dl/x', hive_partitioning = false)) limit 0""") if False else None
import json
rb = C.fetch(['rebuilt/_index.json', '_meta/repair/gaps.json'], Path('dl'))
idx = json.loads(Path(rb['rebuilt/_index.json'][0]).read_text())['entries']
ok = {(e['rel'], e['date'].replace('-', ''), e['expiration'].replace('-', ''), float(e['strike']), e['right'][0].upper()) for e in idx}
print('还原索引', len(idx), '字段', sorted(idx[0]))
gj = json.loads(Path(rb['_meta/repair/gaps.json'][0]).read_text())
print('部分缺口清单', len(gj), sorted(gj[0]) if gj else '')
gl = {(e['rel'], str(e['date'])[:10].replace('-', ''), str(e['expiration'])[:10].replace('-', ''), float(e['strike']), str(e['right'])[0].upper()) for e in gj}
gp = con.execute("select distinct path, date, exp, strike, cp from c_gapcheck where path like '%quote_1m%' or path like '%greeks1%'").fetchall()
miss = [r for r in gp if (r[0][len('extra/'):], str(r[1]), str(r[2]), r[3], r[4]) not in ok]
print('旁注缺口', len(gp), '在还原索引里', len(gp) - len(miss), '不在', len(miss), '；其中在部分缺口清单里', sum((r[0][len('extra/'):], str(r[1]), str(r[2]), r[3], r[4]) in gl for r in miss))
allp = {p for p, *_ in C.listing('extra/option_quote_1m/')}
need = {}
for r in miss:
    d = r[0].rsplit('/', 1)[0]
    alt = [p for p in allp if p.startswith(d + '/') and p.endswith('.parquet') and p != r[0]]
    for a in alt:
        need.setdefault(a, []).append(r)
print('没还原的里，同目录有另一规格文件的', len({tuple(x) for v in need.values() for x in v}))
got = C.fetch(sorted(need), Path('dl'))
have = set()
for a, rs in need.items():
    if a in got:
        for r in rs:
            n = con.execute(f"select count(*) from read_parquet('{got[a][0]}', hive_partitioning = false) where date = {r[1]} and expiration = {r[2]} and strike = {r[3]} and \"right\" = '{r[4]}'").fetchone()[0]
            if n:
                have.add(tuple(r))
print('另一规格里有这个合约·日的', len(have))
for r in sorted(miss):
    if tuple(r) not in have:
        print('GAPMISS', r[0].rsplit('/', 1)[1], *r[1:])
ex = {}
print(con.execute("select count(distinct sym) from c_exp").fetchone())
