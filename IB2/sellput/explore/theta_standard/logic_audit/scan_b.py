"""阶段 b：一个标的一年的盘中数据（1 分钟报价、1 秒现价带、逐笔成交、Greeks 一阶 1 分钟），每一行都读，逐月做。只读。

先把每个合约·日压成一行（行数、时间格是否完整、各类违反的行数、收盘两个时点的报价、内容哈希），再按日汇总、和同天的 EOD / 别的规格 / 别的数据集比。
输出表：
  bday_q   每（标的、数据集、规格、日）基本计数、时间格、全标的静止的分钟段
  vq       每（标的、数据集、规格、日、检查项）：违反的合约·日数 cds、行数 rows、最大幅度 mag
  ex       幅度最大的几个位置（与阶段 a 同一张表）
  bday_qe  1 分钟报价与 EOD 对照      bday_te 逐笔成交与 EOD 对照     xq 窄规格与宽规格对照
  bday_b1  1 秒与 1 分钟对照、现价带覆盖   bday_g1 Greeks 一阶与 1 分钟报价、标的价对照   cond 成交条件代码计数
"""
import shutil
import time
from pathlib import Path

from sqlx import lst

O, C16, C1615 = 34200000, 57600000, 58500000
SCHEMA = {
    'bday_q': 'sym varchar, kind varchar, spec varchar, src varchar, date int, cds int, nrows bigint, nmode int, nfull int, noff int, m0 int, m1 int, novalid int, late_first int, nmin int, nvar int, allzero int, zero1 double, frozen int, frun int, frun_start int, sbad int',
    'vq': 'sym varchar, kind varchar, spec varchar, src varchar, date int, chk varchar, cds bigint, nrows bigint, mag double',
    'bday_qe': 'sym varchar, spec varchar, src varchar, date int, nboth int, only_e int, only_e_vol int, only_q int, eq16 int, eq1615 int, far16 int, far1615 int, e0_q int, e_q0 int, e_noq int',
    'bday_te': 'sym varchar, spec varchar, src varchar, date int, nboth int, only_e int, only_e_vol bigint, only_t int, only_t_vol bigint, vol_eq int, t_gt int, t_lt int, cnt_eq int, hi_out int, lo_out int, hi_eq int, last_eq int, first_eq int, tvol bigint, evol bigint, tcnt bigint, ecnt bigint',
    'xq': 'sym varchar, kind varchar, narrow varchar, wide varchar, date int, n_narrow int, only_n int, only_w int, diff int',
    'bday_b1': 'sym varchar, spec varchar, src varchar, date int, cds int, nboth int, eq int, only_b int, mins bigint, mins_diff bigint, maxdiff double, nexp int, nexp_e int, exp_bad int, band_exp int, band_miss int, band_out int, s double',
    'bday_g1': 'sym varchar, spec varchar, src varchar, date int, cds int, nboth int, qdiff int, only_g int, only_q int, und_multi int, und_zero int, und_open double, und_close double, und_min double, und_max double, und_eod double, und_frun int, und_frun_start int, ums_max_lag int',
    'cond': 'sym varchar, ym int, spec varchar, condition int, n bigint, vol bigint, out_n bigint',
}


def init(res):
    for t, c in SCHEMA.items():
        res.execute(f'create table if not exists {t} ({c})')


def vq(con, sym, kind, spec, src, tbl, items, k=3):
    """tbl 是合约·日表；items = [(名, 违反行数表达式, 幅度表达式)]，违反行数 > 0 算一个合约·日。"""
    li = 'list_filter([' + ', '.join(f"{{'c': '{n}', 'r': nz(({r})::bigint), 'm': ({m})::double}}" for n, r, m in items) + '], lambda x: x.r > 0)'
    con.execute(f"create or replace temp table vv as select date, exp, strike, cp, unnest({li}) f from {tbl}")
    con.execute(f"insert into res.vq select '{sym}', '{kind}', '{spec}', '{src}', date, f.c, count(*), sum(f.r), max(f.m) from vv group by all")
    con.execute(f"""insert into res.ex select '{sym}', '{kind}', '{spec}', f.c, date, exp, strike, cp, f.m from vv
                    qualify row_number() over (partition by f.c order by f.m desc nulls last, date) <= {k}""")
    con.execute('drop table vv')


def rp(files):
    return f'read_parquet({lst(files)}, union_by_name = true, hive_partitioning = false)'


def reg(con, sym, p, loc, src):
    f = loc[0]
    try:
        sig = con.execute(f"select string_agg(name || ':' || coalesce(converted_type::varchar, type), ',' order by name) from parquet_schema('{f}') where type is not null").fetchone()[0]
        n, a, b, d = con.execute(f"select count(*), min(date), max(date), count(distinct date) from read_parquet('{f}', hive_partitioning = false)").fetchone()
        con.execute('insert into res.files values (?,?,?,?,?,?,?,?,?,?,?,?,?,null)', [sym, p['path'], p['kind'], p['spec'], src, loc[1], loc[2], n, a, b, d, sig, p.get('cover')])
        return n > 0
    except Exception as e:  # noqa: BLE001
        con.execute('insert into res.files values (?,?,?,?,?,?,?,null,null,null,null,null,?,?)', [sym, p['path'], p['kind'], p['spec'], src, loc[1], loc[2], p.get('cover'), str(e)[:300]])
        return False


def run(con, u, get):
    sym, year = u['key'][1], u['key'][2]
    dl = 0.0
    refs = [p for p in u['files'] if p.get('role') == 'ref']
    t = time.time()
    got = get([p['path'] for p in refs])
    dl += time.time() - t
    ef = [got[p['path']][0] for p in refs if p['kind'] == 'eod' and p['path'] in got]
    gf = [got[p['path']][0] for p in refs if p['kind'] == 'greekseod' and p['path'] in got]
    if ef:
        con.execute(f"""create or replace table er as select distinct date::int date, expiration::int exp, strike, "right" cp, volume, "count" cnt, "open", high, low, "close", bid, ask from {rp(ef)}""")
    else:
        con.execute('create or replace table er (date int, exp int, strike double, cp varchar, volume bigint, cnt bigint, "open" double, high double, low double, "close" double, bid double, ask double)')
    con.execute('create or replace table px as ' + (f"select date::int date, mode(underlying_price) s from {rp(gf)} where underlying_price > 0 group by 1" if gf else 'select 0 date, 0.0::double s where false'))
    # 没有 Greeks EOD 的日子，用 EOD 平价推标的价
    con.execute("""insert into px with q as (select date, exp, strike, cp, (bid + ask) / 2 m from er where bid > 0 and ask > bid and d8(exp) - d8(date) between 1 and 60), j as (select c.date, c.exp, c.strike, c.m cm, p.m pm from q c join q p
        on c.date = p.date and c.exp = p.exp and c.strike = p.strike and c.cp = 'C' and p.cp = 'P'), x as (select date, min(exp) exp from (select date, exp from j group by all having count(*) >= 3) group by 1)
        select date, arg_min(strike + cm - pm, abs(cm - pm)) from j join x using (date, exp) where date not in (select date from px) group by date""")
    months = sorted({p['a'] for p in u['files'] if p.get('role') != 'ref'})
    for ym in months:
        ps = [p for p in u['files'] if p.get('role') != 'ref' and p['a'] == ym]
        t = time.time()
        got = get([p['path'] for p in ps])
        dl += time.time() - t
        groups = {}
        for p in ps:
            if p['path'] not in got:
                continue
            src = p['root'].split('/')[0]
            if reg(con, sym, p, got[p['path']], src) and src in ('extra', 'partial'):
                groups.setdefault((p['kind'], src, p['spec']), []).append((p, got[p['path']][0]))
        made = {}
        for (kind, src, spec), xs in sorted(groups.items()):
            files = [f for _, f in xs]
            p0 = xs[0][0]
            tb = f'q{len(made)}'
            if kind in ('quote_1m', 'quoteb_1s'):
                quotes(con, sym, kind, src, spec, p0, files, tb, ym)
            elif kind == 'tq':
                trades(con, sym, src, spec, p0, files, tb, ym)
            elif kind == 'greeks1_1m':
                greeks1(con, sym, src, spec, p0, files, tb, ym)
            made[(kind, src, spec)] = (tb, p0, files)
        between(con, sym, made)
        for tb, _, _ in made.values():
            con.execute(f'drop table if exists {tb}')
        for loc in got.values():
            if 'dl/' in str(loc[0]) or str(loc[0]).startswith('dl'):
                Path(loc[0]).unlink(missing_ok=True)
    return dl


def win(spec):
    import re
    m = re.search(r'_(\d{4})-(\d{4})', spec)
    f = lambda s: (int(s[:2]) * 60 + int(s[2:])) * 60000   # noqa: E731
    return f(m[1]), f(m[2])


GRID = """((m1 - m0) // {st} + 1)"""


def quotes(con, sym, kind, src, spec, p, files, tb, ym):
    st = 60000 if kind == 'quote_1m' else 1000
    a, b = win(spec)
    full = (b - a) // st + 1
    con.execute(f"""create or replace table {tb} as select date::int date, expiration::int exp, strike, "right" cp, count(*)::int n, min(ms_of_day) m0, max(ms_of_day) m1,
        sum((ms_of_day - {O}) // {st})::hugeint s1, sum(((ms_of_day - {O}) // {st})::bigint * ((ms_of_day - {O}) // {st}))::hugeint q2,
        count(*) filter (ms_of_day % {st} <> 0) offg,
        count(*) filter (bid > ask and ask > 0) cr, max(bid - ask) filter (bid > ask and ask > 0) crm, count(*) filter (bid = ask and ask > 0) lk,
        count(*) filter (ask <= 0) z, max(ms_of_day) filter (ask <= 0) zl, min(ms_of_day) filter (ask > 0) v0,
        count(*) filter (bid > 0 and ask <= 0) bna, count(*) filter (bid < 0 or ask < 0) neg, count(*) filter (bid_size < 0 or ask_size < 0) negs,
        count(*) filter ((bid > 0 and bid_size = 0) or (ask > 0 and ask_size = 0)) sz0,
        count(*) filter (bid is null or ask is null or bid_size is null or ask_size is null or ms_of_day is null or bid_exchange is null or ask_exchange is null or bid_condition is null or ask_condition is null) nul,
        count(*) filter (isnan(bid) or isnan(ask) or isinf(bid) or isinf(ask)) nan, count(*) filter ("right" = 'P' and bid > strike) pgk, max(bid) bmax,
        count(*) filter (symbol <> '{sym}') sb,
        bit_xor(hash(ms_of_day, bid, ask, bid_size, ask_size)) h, bit_xor(hash(ms_of_day, bid, ask)) hba,
        bit_xor(hash(ms_of_day, bid, ask)) filter (ms_of_day <= {C16} and ms_of_day % 60000 = 0) h16, count(*) filter (ms_of_day <= {C16} and ms_of_day % 60000 = 0) n16,
        max(bid) filter (ms_of_day = {C16}) b16, max(ask) filter (ms_of_day = {C16}) a16, max(bid) filter (ms_of_day = {C1615}) b1615, max(ask) filter (ms_of_day = {C1615}) a1615
        from {rp(files)} group by 1, 2, 3, 4""")
    con.execute(f"""create or replace temp table sg as select date::int date, ms_of_day ms, bit_xor(hash(expiration, strike, "right", bid, ask, bid_size, ask_size)) h, count(*) n, count(*) filter (ask <= 0) z
        from {rp(files)} group by 1, 2""")
    # 全标的静止：这一分钟（秒）所有合约的报价与上一格完全相同；只在 09:31–16:00 数，找最长一段
    con.execute(f"""create or replace temp table fz as with a as (select date, ms, h = lag(h) over w and n = lag(n) over w f from sg where ms between {O} and {C16} window w as (partition by date order by ms)),
        b as (select date, ms, f, row_number() over (partition by date order by ms) - row_number() over (partition by date, f order by ms) g from a),
        c as (select date, g, count(*) k, min(ms) m from b where f group by all) select date, sum(k) fr, max(k) run, arg_max(m, k) st from c group by date""")
    dte = p['dte']
    con.execute(f"""create or replace temp table t as select q.*, px.s, md.nm from {tb} q left join px using (date) join (select date, mode(n) nm from {tb} group by 1) md using (date)""")
    con.execute(f"""insert into res.bday_q select '{sym}', '{kind}', '{spec}', '{src}', d.date, d.cds, d.r, d.nm, d.nf, d.no, d.m0, d.m1, d.nv, d.lf, sg.k, sg.nv, sg.az, sg.z1, nz(fz.fr), nz(fz.run), fz.st, d.sb from (
        select date, count(*) cds, sum(n) r, any_value(nm) nm, count(*) filter (n = {full}) nf, count(*) filter (n <> nm) "no", min(m0) m0, max(m1) m1, count(*) filter (v0 is null) nv,
        count(*) filter (v0 > {O} + 1800000) lf, sum(sb) sb from t group by 1) d
        left join (select date, count(*) k, count(distinct n) nv, count(*) filter (z = n) az, max(z::double / n) filter (ms = {O}) z1 from sg group by 1) sg using (date) left join fz using (date)""")
    vq(con, sym, kind, spec, src, 't', [
        ('crossed', 'cr', 'crm'), ('zero_mid', 'case when zl > v0 then z end', 'zl - v0'), ('bid_noask', 'bna', '1'), ('neg_price', 'neg', '1'), ('neg_size', 'negs', '1'),
        ('size0', 'sz0', '1'), ('null', 'nul', '1'), ('nan', 'nan', '1'), ('put_bid_gt_k', 'pgk', 'bmax - strike'),
        ('call_bid_gt_s', "case when cp = 'C' and s > 0 and bmax > s * 1.25 + 1 then 1 end", 'bmax / s'), ('off_grid', 'offg', '1'),
        ('grid_gap', f"greatest({GRID.format(st=st)} - n, 0)", f"{GRID.format(st=st)} - n"),
        ('grid_dup', f"case when n > {GRID.format(st=st)} then n - {GRID.format(st=st)} when n = {GRID.format(st=st)} and offg = 0 and (s1 * 2 <> n::hugeint * ((m0 - {O}) // {st} + (m1 - {O}) // {st}) or q2 <> s2((m1 - {O}) // {st}) - s2((m0 - {O}) // {st} - 1)) then 1 end", 'n'),
        ('out_window', f'case when m0 < {a} or m1 > {b} then 1 end', f'greatest({a} - m0, m1 - {b})'), ('n_off_mode', 'case when n <> nm then abs(n - nm) end', 'abs(n - nm)'),
        ('symbol', 'sb', '1'), ('exp_lt_date', 'case when exp < date then n end', '1'), ('exp_weekend', 'case when isodow(d8(exp)) >= 6 then n end', '1'),
        ('dte_gt', f'case when d8(exp) - d8(date) > {dte if dte is not None else 99999} then n end', 'd8(exp) - d8(date)'), ('date_tag', f'case when date // 100 <> {ym} then n end', '1'),
        ('date_weekend', 'case when isodow(d8(date)) >= 6 then n end', '1'), ('strike_bad', 'case when not strike > 0 then n end', '1')])
    if kind == 'quote_1m':
        far = lambda b_, a_: f"({a_} > 0 and e.ask > 0 and abs(({b_} + {a_}) - (e.bid + e.ask)) / 2 > greatest(0.10, 0.2 * (e.bid + e.ask) / 2))"   # noqa: E731
        con.execute(f"""insert into res.bday_qe select '{sym}', '{spec}', '{src}', coalesce(q.date, e.date) dt, count(*) filter (q.date is not null and e.date is not null), count(*) filter (q.date is null),
            count(*) filter (q.date is null and e.volume > 0), count(*) filter (e.date is null), count(*) filter (q.b16 = e.bid and q.a16 = e.ask), count(*) filter (q.b1615 = e.bid and q.a1615 = e.ask),
            count(*) filter ({far('q.b16', 'q.a16')}), count(*) filter ({far('q.b1615', 'q.a1615')}), count(*) filter (e.bid = 0 and e.ask = 0 and coalesce(q.a1615, q.a16) > 0),
            count(*) filter (e.ask > 0 and coalesce(q.a1615, q.a16) = 0), count(*) filter (e.bid = 0 and e.ask = 0)
            from {tb} q full join (select * from er where date // 100 = {ym} and d8(exp) - d8(date) <= {dte if dte is not None else 99999} and exp >= date) e
            on q.date = e.date and q.exp = e.exp and q.strike = e.strike and q.cp = e.cp group by dt""")
    else:
        import re
        bd, nx = int(re.search(r'_b(\d+)', spec)[1]), int(re.search(r'_n(\d+)', spec)[1])
        con.execute(f"""create or replace temp table wx as select date, exp from (select distinct date, exp from er where exp >= date and date // 100 = {ym} and d8(exp) - d8(date) <= {dte if dte is not None else 99999}) qualify row_number() over (partition by date order by exp) <= {nx}""")
        con.execute(f"""create or replace temp table bc as with e as (select date, exp, strike, cp, s, abs(strike / s - 1) d from er join wx using (date, exp) join px using (date) where s > 0),
            j as (select coalesce(q.date, e.date) date, q.date is null nq, e.date is null ne, e.d from (select date, exp, strike, cp from {tb}) q full join e on q.date = e.date and q.exp = e.exp and q.strike = e.strike and q.cp = e.cp)
            select date, count(*) filter (not ne and d <= {bd} / 100.0 - 0.004) be, count(*) filter (nq and d <= {bd} / 100.0 - 0.004) bm, count(*) filter (not nq and (ne or d > {bd} / 100.0 + 0.004)) bo from j group by 1""")


def between(con, sym, made):
    """同月不同规格、不同数据集之间逐合约·日对照。"""
    q1 = {k: v for k, v in made.items() if k[0] == 'quote_1m'}
    for src in ('extra', 'partial'):
        for kind in ('quote_1m', 'tq'):
            xs = sorted(((k, v) for k, v in made.items() if k[0] == kind and k[1] == src), key=lambda kv: (kv[1][1]['alldte'], kv[1][1]['dte'] or 0, kv[0][2]), reverse=True)
            if len(xs) > 1:
                (wk, (wt, wp, _)) = xs[0]
                for nk, (nt, np_, _) in xs[1:]:
                    eq = 'a.n16 = b.n16 and a.h16 = b.h16' if kind == 'quote_1m' else 'a.n = b.n and a.h = b.h'
                    con.execute(f"""insert into res.xq select '{sym}', '{kind}', '{nk[2]}', '{wk[2]}', coalesce(a.date, b.date) d, count(a.date), count(*) filter (b.date is null), count(*) filter (a.date is null),
                        count(*) filter (a.date is not null and b.date is not null and not ({eq})) from {nt} a full join (select * from {wt} where d8(exp) - d8(date) <= {np_['dte']}) b
                        on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp group by d""")
        wide = max((v for k, v in q1.items() if k[1] == src), key=lambda v: (v[1]['dte'] or 0), default=None)
        for k, (bt, bp, bf) in made.items():
            if k[0] == 'quoteb_1s' and k[1] == src:
                one_sec(con, sym, src, k[2], bt, bf, wide)
            if k[0] == 'greeks1_1m' and k[1] == src:
                m = [v for kk, v in q1.items() if kk[1] == src and v[1]['dte'] == bp['dte'] and win(kk[2]) == win(k[2])]
                g1_quote(con, sym, src, k[2], bt, m[0] if m else None)


def one_sec(con, sym, src, spec, bt, bf, wide):
    if wide:
        wt, _, wf = wide
        con.execute(f"""create or replace temp table c1 as select b.date, b.exp, b.strike, b.cp, w.date is null nw, b.n16 = w.n16 and b.h16 = w.h16 eq from {bt} b left join {wt} w
            on b.date = w.date and b.exp = w.exp and b.strike = w.strike and b.cp = w.cp""")
        con.execute('create or replace temp table df as select date, exp, strike, cp from c1 where not nw and not eq')
        if con.execute('select count(*) from df').fetchone()[0]:
            sel = f"""select r.date::int date, expiration::int exp, r.strike, "right" cp, ms_of_day ms, bid, ask from {{}} r join df on r.date = df.date and r.expiration = df.exp and r.strike = df.strike and r."right" = df.cp
                where ms_of_day % 60000 = 0 and ms_of_day <= {C16}"""
            con.execute(f"""create or replace temp table mm as select a.date, a.exp, a.strike, a.cp, count(*) k, count(*) filter (a.bid <> b.bid or a.ask <> b.ask) dk, max(greatest(abs(a.bid - b.bid), abs(a.ask - b.ask))) md
                from ({sel.format(rp(bf))}) a join ({sel.format(rp(wf))}) b using (date, exp, strike, cp, ms) group by all""")
            con.execute(f"insert into res.ex select '{sym}', 'x_1s1m', '{spec}', 'minute_diff', date, exp, strike, cp, md from mm where dk > 0 order by md desc limit 3")
        else:
            con.execute('create or replace temp table mm (date int, exp int, strike double, cp varchar, k bigint, dk bigint, md double)')
        con.execute("""create or replace temp table c2 as select date, count(*) filter (not nw) nb, count(*) filter (eq) eq, count(*) filter (nw) ob from c1 group by 1""")
        con.execute('create or replace temp table m2 as select date, sum(k) k, sum(dk) dk, max(md) md from mm group by 1')
    else:
        con.execute('create or replace temp table c2 (date int, nb int, eq int, ob int); create or replace temp table m2 (date int, k bigint, dk bigint, md double)')
    con.execute(f"""insert into res.bday_b1 select '{sym}', '{spec}', '{src}', d.date, d.cds, c2.nb, c2.eq, c2.ob, m2.k, m2.dk, m2.md, d.ne, w.ne, d.xb, bc.be, bc.bm, bc.bo, px.s from
        (select b.date, count(*) cds, count(distinct b.exp) ne, count(distinct case when wx.exp is null then b.exp end) xb from {bt} b left join wx on wx.date = b.date and wx.exp = b.exp group by 1) d
        left join (select date, count(*) ne from wx group by 1) w using (date) left join c2 using (date) left join m2 using (date) left join bc using (date) left join px using (date)""")


def greeks1(con, sym, src, spec, p, files, tb, ym):
    a, b = win(spec)
    full = (b - a) // 60000 + 1
    con.execute(f"""create or replace table {tb} as select date::int date, expiration::int exp, strike, "right" cp, count(*)::int n, min(ms_of_day) m0, max(ms_of_day) m1,
        sum((ms_of_day - {O}) // 60000)::hugeint s1, sum(((ms_of_day - {O}) // 60000)::bigint * ((ms_of_day - {O}) // 60000))::hugeint q2, count(*) filter (ms_of_day % 60000 <> 0) offg,
        bit_xor(hash(ms_of_day, bid, ask)) hba,
        count(*) filter (delta is null or theta is null or vega is null or rho is null or epsilon is null or "lambda" is null or implied_volatility is null or iv_error is null or underlying_price is null) nul,
        count(*) filter (isnan(delta) or isnan(theta) or isnan(vega) or isnan(rho) or isnan(epsilon) or isnan("lambda") or isnan(implied_volatility) or isnan(iv_error) or isnan(underlying_price)) nan,
        count(*) filter (isinf(delta) or isinf(theta) or isinf(vega) or isinf(rho) or isinf(epsilon) or isinf("lambda") or isinf(implied_volatility) or isinf(iv_error)) inf,
        count(*) filter (("right" = 'C' and (delta < -1e-6 or delta > 1 + 1e-6)) or ("right" = 'P' and (delta > 1e-6 or delta < -1 - 1e-6))) dr, max(abs(delta)) dm,
        count(*) filter (vega < -1e-9) vn, count(*) filter (implied_volatility < 0) ivn, count(*) filter (implied_volatility = 0 and bid > 0 and ask > 0) iv0, max(implied_volatility) ivm, count(*) filter (implied_volatility > 5) ivh,
        count(*) filter (underlying_price <= 0) u0, count(*) filter (underlying_date <> date) ud, count(*) filter (underlying_ms_of_day > ms_of_day) uf, max(ms_of_day - underlying_ms_of_day) ul,
        count(*) filter (bid > ask and ask > 0) cr, max(bid - ask) crm, count(*) filter (abs(iv_error) > 0.1 and bid > 0) ive, count(*) filter (symbol <> '{sym}') sb
        from {rp(files)} group by 1, 2, 3, 4""")
    con.execute(f"""create or replace temp table um as select date::int date, ms_of_day ms, count(distinct underlying_price) k, min(underlying_price) u, count(*) filter (underlying_price <= 0) z from {rp(files)} group by 1, 2""")
    con.execute(f"""create or replace temp table uf as with a as (select date, ms, u = lag(u) over (partition by date order by ms) f from um where ms between {O} and {C16}),
        b as (select date, ms, f, row_number() over (partition by date order by ms) - row_number() over (partition by date, f order by ms) g from a), c as (select date, g, count(*) k, min(ms) m from b where f group by all)
        select date, max(k) run, arg_max(m, k) st from c group by date""")
    grid = GRID.format(st=60000)
    con.execute(f"create or replace temp table t as select q.*, md.nm from {tb} q join (select date, mode(n) nm from {tb} group by 1) md using (date)")
    con.execute(f"""insert into res.bday_q select '{sym}', 'greeks1_1m', '{spec}', '{src}', date, count(*), sum(n), any_value(nm), count(*) filter (n = {full}), count(*) filter (n <> nm), min(m0), max(m1), null, null, null, null, null, null, null, null, null, sum(sb) from t group by date""")
    vq(con, sym, 'greeks1_1m', spec, src, 't', [
        ('g_null', 'nul', '1'), ('g_nan', 'nan', '1'), ('g_inf', 'inf', '1'), ('delta_rng', 'dr', 'dm'), ('vega_neg', 'vn', '1'), ('iv_neg', 'ivn', '1'), ('iv0_quoted', 'iv0', '1'), ('iv_hi', 'ivh', 'ivm'),
        ('und0', 'u0', '1'), ('und_date', 'ud', '1'), ('und_future', 'uf', '1'), ('crossed', 'cr', 'crm'), ('iv_err_big', 'ive', '1'), ('off_grid', 'offg', '1'),
        ('grid_gap', f'greatest({grid} - n, 0)', f'{grid} - n'),
        ('grid_dup', f"case when n > {grid} then n - {grid} when n = {grid} and offg = 0 and (s1 * 2 <> n::hugeint * ((m0 - {O}) // 60000 + (m1 - {O}) // 60000) or q2 <> s2((m1 - {O}) // 60000) - s2((m0 - {O}) // 60000 - 1)) then 1 end", 'n'),
        ('n_off_mode', 'case when n <> nm then abs(n - nm) end', 'abs(n - nm)'), ('symbol', 'sb', '1'), ('exp_lt_date', 'case when exp < date then n end', '1'),
        ('dte_gt', f"case when d8(exp) - d8(date) > {p['dte'] or 99999} then n end", 'd8(exp) - d8(date)'), ('date_tag', f'case when date // 100 <> {ym} then n end', '1')])


def g1_quote(con, sym, src, spec, gt, q):
    if q:
        con.execute(f"""create or replace temp table gq as select coalesce(a.date, b.date) date, count(*) filter (a.date is not null and b.date is not null) nb, count(*) filter (a.date is not null and b.date is not null and (a.n <> b.n or a.hba <> b.hba)) df,
            count(*) filter (b.date is null) og, count(*) filter (a.date is null) oq from {gt} a full join {q[0]} b on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp group by 1""")
    else:
        con.execute('create or replace temp table gq (date int, nb int, df int, og int, oq int)')
    con.execute(f"""insert into res.bday_g1 select '{sym}', '{spec}', '{src}', d.date, d.cds, gq.nb, gq.df, gq.og, gq.oq, um2.mu, um2.z, um2.uo, um2.uc, um2.un, um2.ux, px.s, uf.run, uf.st, d.ul from
        (select date, count(*) cds, max(ul) ul from {gt} group by 1) d left join gq using (date) left join
        (select date, count(*) filter (k > 1) mu, count(*) filter (z > 0) z, min(u) filter (ms = {O}) uo, min(u) filter (ms = {C16}) uc, min(u) filter (u > 0) un, max(u) ux from um group by 1) um2 using (date)
        left join px using (date) left join uf using (date)""")


def trades(con, sym, src, spec, p, files, tb, ym):
    a, b = win(spec)
    con.execute(f"""create or replace table {tb} as select date::int date, expiration::int exp, strike, "right" cp, count(*)::int n, min(ms_of_day) m0, max(ms_of_day) m1, sum(size)::bigint vol,
        count(distinct hash(ms_of_day, sequence, exchange, price, size, condition)) nd, count(distinct hash(ms_of_day, sequence)) ns,
        max(price) pmax, min(price) pmin, arg_max(price, ms_of_day::bigint * 4294967296 + sequence) pl, arg_min(price, ms_of_day::bigint * 4294967296 + sequence) pf,
        count(*) filter (price <= 0) p0, count(*) filter (size <= 0) s0, count(*) filter (quote_ms_of_day > ms_of_day) qf, max(quote_ms_of_day - ms_of_day) qfm, count(*) filter (ms_of_day - quote_ms_of_day > 600000) qs,
        count(*) filter (bid > ask and ask > 0) cr, max(bid - ask) filter (bid > ask and ask > 0) crm, count(*) filter (ask <= 0) a0, count(*) filter (bid < 0 or ask < 0) neg,
        count(*) filter (ask > 0 and ask >= bid and (price > ask + greatest(0.05, 0.1 * ask) or price < bid - greatest(0.05, 0.1 * bid))) ob,
        count(*) filter (ask > 0 and ask >= bid and (price > 2 * ask + 0.5 or price < 0.5 * bid - 0.5)) fr, max(case when ask > 0 then greatest(price - ask, bid - price) end) frm,
        count(*) filter (price is null or size is null or bid is null or ask is null or sequence is null or condition is null or quote_ms_of_day is null) nul, count(*) filter (isnan(price) or isnan(bid) or isnan(ask)) nan,
        count(*) filter ("right" = 'P' and price > strike) pgk, count(*) filter (symbol <> '{sym}') sb, bit_xor(hash(ms_of_day, sequence, price, size, bid, ask)) h
        from {rp(files)} group by 1, 2, 3, 4""")
    con.execute(f"""insert into res.cond select '{sym}', {ym}, '{spec}', condition, count(*), sum(size), count(*) filter (ask > 0 and ask >= bid and (price > ask + greatest(0.05, 0.1 * ask) or price < bid - greatest(0.05, 0.1 * bid)))
        from {rp(files)} group by condition""")
    con.execute(f'create or replace temp table t as select q.*, px.s from {tb} q left join px using (date)')
    con.execute(f"""insert into res.bday_q select '{sym}', 'tq', '{spec}', '{src}', date, count(*), sum(n), null, null, null, min(m0), max(m1), null, null, null, null, null, null, null, null, null, sum(sb) from t group by date""")
    vq(con, sym, 'tq', spec, src, 't', [
        ('price0', 'p0', '1'), ('size0', 's0', '1'), ('quote_future', 'qf', 'qfm'), ('quote_stale10m', 'qs', '1'), ('crossed', 'cr', 'crm'), ('ask0', 'a0', '1'), ('neg_price', 'neg', '1'),
        ('out_nbbo', 'ob', 'frm'), ('far_nbbo', 'fr', 'frm'), ('null', 'nul', '1'), ('nan', 'nan', '1'), ('put_px_gt_k', 'pgk', 'pmax - strike'),
        ('call_px_gt_s', "case when cp = 'C' and s > 0 and pmax > s * 1.25 + 1 then 1 end", 'pmax / s'), ('dup', 'n - nd', 'n - nd'), ('dup_seq', 'nd - ns', 'nd - ns'),
        ('out_window', f'case when m0 < {a} or m1 > {b} then 1 end', f'greatest({a} - m0, m1 - {b})'), ('symbol', 'sb', '1'), ('exp_lt_date', 'case when exp < date then n end', '1'),
        ('dte_gt', f"case when d8(exp) - d8(date) > {p['dte'] if p['dte'] is not None else 99999} then n end", 'd8(exp) - d8(date)'), ('date_tag', f'case when date // 100 <> {ym} then n end', '1'),
        ('date_weekend', 'case when isodow(d8(date)) >= 6 then n end', '1'), ('strike_bad', 'case when not strike > 0 then n end', '1')])
    dte = p['dte'] if p['dte'] is not None else 99999
    con.execute(f"""create or replace temp table te as select coalesce(q.date, e.date) date, coalesce(q.exp, e.exp) exp, coalesce(q.strike, e.strike) strike, coalesce(q.cp, e.cp) cp, q.date is null nt, e.date is null ne,
        nz(q.vol) tv, nz(e.volume) ev, nz(q.n) tn, nz(e.cnt) en, q.pmax, q.pmin, q.pl, q.pf, e.high, e.low, e."close" cl, e."open" op
        from {tb} q full join (select * from er where date // 100 = {ym} and volume > 0 and d8(exp) - d8(date) <= {dte}) e on q.date = e.date and q.exp = e.exp and q.strike = e.strike and q.cp = e.cp""")
    con.execute(f"""insert into res.bday_te select '{sym}', '{spec}', '{src}', date, count(*) filter (not nt and not ne), count(*) filter (nt), nz(sum(ev) filter (nt)), count(*) filter (ne), nz(sum(tv) filter (ne)),
        count(*) filter (not nt and not ne and tv = ev), count(*) filter (not nt and not ne and tv > ev), count(*) filter (not nt and not ne and tv < ev), count(*) filter (not nt and not ne and tn = en),
        count(*) filter (pmax > high + 1e-9), count(*) filter (pmin < low - 1e-9), count(*) filter (pmax = high), count(*) filter (pl = cl), count(*) filter (pf = op), sum(tv), sum(ev), sum(tn), sum(en) from te group by date""")
    con.execute(f"""insert into res.ex select '{sym}', 'x_te', '{spec}', c, date, exp, strike, cp, m from (select *, unnest([{{'c': 'tq_gt_eod', 'm': tv - ev}}, {{'c': 'tq_lt_eod', 'm': ev - tv}}, {{'c': 'hi_out', 'm': pmax - high}}, {{'c': 'lo_out', 'm': low - pmin}}], recursive := true) from te)
        where m > 0 qualify row_number() over (partition by c order by m desc) <= 3""")
