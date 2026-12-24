"""开扫以后新写进去、改写过的文件（主要是 12 月补回来的几天）：逐个打开，查完整性和互相对不对得上。只读，只打印计数、日期与标的。"""
from collections import defaultdict
from pathlib import Path

import common as C
from report_util import db, show
from sqlx import lst

con = db()
con.execute("set preserve_insertion_order=false; set temp_directory='ddtmp'")
old = {}
for ln in open(next(Path('prev').rglob('listing.tsv'))):
    p, s, h, u = ln.rstrip('\n').split('\t')
    if p != 'path':
        old[p] = h
new = [(r[0], int(r[1] or 0)) for r in C.listing() if old.get(r[0]) != r[2] and r[0].endswith('.parquet')]
print('要查的 parquet', len(new), sum(s for _, s in new) / 1e9, 'GB')
by = defaultdict(list)
for p, s in new:
    q = C.parse(p)
    by[(q['root'].split('/')[0], q['kind']) if q else ('其它', p.split('/')[0])].append(p)
print({k: len(v) for k, v in by.items()})
SYM = "regexp_extract(filename, 'underlying=([^/]+)/', 1) sym"
got, bad = {}, []


def rd(ps, extra=''):
    g = {}
    for i in range(0, len(ps), 400):
        g.update(C.fetch(ps[i:i + 400], Path('dl')))
    ok = []
    for p, v in g.items():
        try:
            con.execute(f"select count(*) from read_parquet('{v[0]}')").fetchone()
            ok.append(v[0])
        except Exception as e:  # noqa: BLE001
            bad.append((p, str(e)[:120]))
    if len(g) != len(ps):
        print('没下到', [p for p in ps if p not in g][:5])
    return f'read_parquet({lst(ok)}, union_by_name = true, hive_partitioning = false, filename = true)'


K = 'date::int date, expiration::int exp, strike, "right" cp'
con.execute(f'''create table e as select {SYM}, {K}, bid, ask, "open", high, low, "close", volume vol, "count" cnt from {rd(by[('partial', 'eod')])}''')
con.execute(f"create table o as select {SYM}, {K}, open_interest oi from {rd(by[('partial', 'oi')])}")
show(con, 'EOD 每天', "select date, count(distinct sym) syms, count(*) n, count(*) - count(distinct (sym, exp, strike, cp)) dup, sum(vol)::bigint vol, count(*) filter (bid = 0 and ask = 0) z, count(*) filter (bid > ask and ask > 0) cr, count(*) filter (exp < date) expd, count(*) filter (least(bid, ask, open, high, low, close) < 0) neg, count(*) filter (vol > 0 and (greatest(open, close) > high + 1e-6 or least(open, close) < low - 1e-6)) oc from e group by 1 order by 1")
show(con, 'EOD 过半报价为 0 的标的·日', "select date, count(*) syms, string_agg(sym || ':' || z || '/' || n, ' ' order by n desc)[1:300] from (select sym, date, count(*) n, count(*) filter (bid = 0 and ask = 0) z from e group by 1, 2 having n >= 20 and z > 0.5 * n) group by 1 order by 1")
show(con, '买价高于卖价的标的·日', "select date, count(distinct sym) syms, string_agg(sym || ':' || c, ' ' order by c desc)[1:300] from (select sym, date, count(*) c from e where bid > ask and ask > 0 group by 1, 2) group by 1 order by 1")
show(con, '持仓量每天', "select date, count(distinct sym) syms, count(*) n, count(*) - count(distinct (sym, exp, strike, cp)) dup, sum(oi)::bigint oi from o group by 1 order by 1")
show(con, '持仓量与前一天相同的比例', "select a.date, count(*) n, avg((a.oi = b.oi)::int) same from o a join o b on a.sym = b.sym and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp and ((a.date = 20261221 and b.date = 20261218) or (a.date = 20261222 and b.date = 20261221)) where a.oi > 0 group by 1 order by 1")
con.execute("create table ref as select sym, max(n) n from bday_eod where src = 'partial' and date = 20261217 group by 1")
con.execute("create table refg as select sym, max(n) n from bday_gk where src = 'partial' and date = 20261217 group by 1")
con.execute("create table refo as select sym, max(n) n from bday_oi where src = 'partial' and date = 20261217 group by 1")
for t, r, nm in (('e', 'ref', 'EOD'), ('o', 'refo', '持仓量')):
    show(con, f'{nm}：12-17 有、这几天没有的标的', f"select d.date, count(*) n, string_agg(r.sym, ' ' order by r.n desc)[1:300] eg from {r} r cross join (select distinct date from {t}) d left join (select distinct sym, date from {t}) x on x.sym = r.sym and x.date = d.date where x.sym is null group by 1 order by 1")
con.execute(f"create table g as select {SYM}, {K}, bid, ask, implied_volatility iv, delta, underlying_price s from {rd(by[('partial', 'greekseod')])}")
show(con, 'Greeks EOD 每天', "select date, count(distinct sym) syms, count(*) n, count(*) - count(distinct (sym, exp, strike, cp)) dup, count(*) filter (s <= 0) s0, count(distinct sym) filter (s <= 0) s0sym, count(*) filter (iv = 0 and bid > 0) iv0, count(*) filter (abs(delta) > 1.000001) dbad from g group by 1 order by 1")
show(con, 'Greeks EOD：12-17 有、这几天没有的标的', "select d.date, count(*) n, string_agg(r.sym, ' ' order by r.n desc)[1:200] eg from refg r cross join (select distinct date from g) d left join (select distinct sym, date from g) x on x.sym = r.sym and x.date = d.date where x.sym is null group by 1 order by 1")
show(con, 'Greeks 与 EOD', "select g.date, count(*) n, count(e.sym) hit, count(*) filter (e.bid <> g.bid or e.ask <> g.ask) qdiff from g left join e using (sym, date, exp, strike, cp) group by 1 order by 1")
con.execute(f"create table t as select {SYM}, {K}, count(*) n, sum(size)::bigint vol, count(*) - count(distinct hash(ms_of_day, sequence, exchange, price, size, condition)) dup, min(ms_of_day) m0, max(ms_of_day) m1 from {rd(by[('partial', 'tq')])} group by 1, 2, 3, 4, 5")
show(con, '逐笔成交每天', "select t.date, count(distinct t.sym) syms, sum(n)::bigint n, sum(dup)::bigint dup, sum(t.vol)::bigint tvol, sum(e.vol)::bigint evol, count(*) filter (e.sym is null) no_eod, min(m0) / 3600000.0 a, max(m1) / 3600000.0 b from t left join e using (sym, date, exp, strike, cp) group by 1 order by 1")
con.execute("create table q as select '' sym, 0 date, 0 exp, 0.0::double strike, '' cp, 0 n, 0 cr, 0 z, 0.0::double b16, 0.0::double a16, 0.0::double b1615, 0.0::double a1615, '' kind where false")
for kind in ('quote_1m', 'quoteb_1s'):
    for p in by[('partial', kind)]:
        src = rd([p])
        con.execute(f"insert into q select {SYM}, {K}, count(*), count(*) filter (bid > ask and ask > 0), count(*) filter (ask <= 0), max(bid) filter (ms_of_day = 57600000), max(ask) filter (ms_of_day = 57600000), max(bid) filter (ms_of_day = 58500000), max(ask) filter (ms_of_day = 58500000), '{kind}' from {src} group by 1, 2, 3, 4, 5")
        (Path('dl') / p).unlink(missing_ok=True)
show(con, '1 分钟与 1 秒每天', "select kind, date, count(distinct sym) syms, count(*) cds, sum(n)::bigint n, count(distinct n) grids, min(n), max(n), sum(cr)::bigint cr, count(*) filter (z = n) allzero from q group by 1, 2 order by 1, 2")
show(con, '1 分钟收盘与 EOD', "select q.date, count(*) n, count(*) filter (e.bid = b16 and e.ask = a16) eq16, count(*) filter (e.bid = b1615 and e.ask = a1615) eq1615 from q join e using (sym, date, exp, strike, cp) where kind = 'quote_1m' group by 1 order by 1")
show(con, '1 分钟：EOD 有而分钟没有（到期 45 天内）', "select e.date, count(*) n, count(distinct e.sym) syms from e join (select distinct sym, date from q where kind = 'quote_1m') d using (sym, date) left join (select * from q where kind = 'quote_1m') q using (sym, date, exp, strike, cp) where q.sym is null and make_date((e.exp // 10000)::int, ((e.exp // 100) % 100)::int, (e.exp % 100)::int) - make_date((e.date // 10000)::int, ((e.date // 100) % 100)::int, (e.date % 100)::int) between 0 and 45 group by 1 order by 1")
for k in by:
    if k[0] != 'partial':
        r = rd(by[k])
        show(con, f'{k} 改写或新增', f"select count(*) n, count(distinct filename) files, count(distinct date) d, min(date), max(date), count(*) - count(distinct (filename, date, expiration, strike, \"right\"{', ms_of_day' if 'quote' in str(k[1]) else ''})) dup from {r}")
print('打不开', bad)
