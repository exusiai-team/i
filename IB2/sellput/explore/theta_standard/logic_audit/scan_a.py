"""阶段 a：一个标的全部年份的日线级数据（EOD、持仓量、Greeks EOD），逐行查。只读。

输出表（只有计数和位置，不含报价行）：
  files    每个文件：行数、日期范围、天数、列类型签名、是否被年文件盖住
  bday_*   每（标的、规格、来源、日）一行的基本计数
  vday     每（标的、数据、规格、来源、日、检查项）一行：违反行数 n、最大幅度 mag（只存 n > 0）
  ex       每（标的、规格、检查项）幅度最大的几个合约位置
  xcov     被盖住的月文件与年文件逐日比较
"""
from sqlx import lst

SRC = "case when root like 'extra/%' then 'extra' when root like 'partial/%' then 'partial' when root like 'remapped/%' then 'remapped' else 'rebuilt' end"
TAIL = """create table if not exists {t} ({c})"""
SCHEMA = {
    'files': 'sym varchar, path varchar, kind varchar, spec varchar, src varchar, size bigint, hash varchar, rows bigint, dmin int, dmax int, ndays int, sig varchar, cover varchar, err varchar',
    'vday': 'sym varchar, kind varchar, spec varchar, src varchar, date int, chk varchar, n bigint, mag double',
    'ex': 'sym varchar, kind varchar, spec varchar, chk varchar, date int, exp int, strike double, cp varchar, mag double',
    'xcov': 'sym varchar, path varchar, cover varchar, days int, days_equal int, rows bigint, cover_rows bigint, days_absent int',
    'bday_eod': 'sym varchar, spec varchar, src varchar, date int, n int, ncall int, nexp int, nvol int, vol bigint, cnt bigint, noquote int, bid0 int, locked int, cr_min int, cr_max int, lt_max int, dte_max int, dup int',
    'bday_oi': 'sym varchar, spec varchar, src varchar, date int, n int, nexp int, oi bigint, oi0 int, ms_min int, ms_max int, dup int',
    'bday_gk': 'sym varchar, spec varchar, src varchar, date int, n int, iv0 int, delta0 int, noquote int, und_n int, und_min double, und_max double, ums_min int, ums_max int, ms_min int, ms_max int, r_med double, r05 double, r95 double, nr int, tgap_med double, iverr int, dup int',
    'bday_x': 'sym varchar, date int, di int, s_par double, par_hs double, par_dte int, par_n int, und double, both_eg int, only_e_g int, only_g int, both_eo int, only_e_o int, only_e_o_new int, only_e_o_vol int, only_o int, hole1 int, holem int, nv2 int, ncopy int, nq2 int, nqcopy int',
    'bday_doi': 'sym varchar, date int, n int, nsame int, ninc int, nvol int, bad_same int, bad_next int, bad_prev int, exc_same bigint',
    'xspec': 'sym varchar, kind varchar, narrow varchar, wide varchar, date int, n_narrow int, n_wide int, only_n int, only_w int, diff int, d_trade int, d_quote int, d_size int, only_n_exp int',
    'bday_rm': 'sym varchar, kind varchar, date int, codes varchar, n int, official_n int, dup int, in_prev int, in_next int, und double, und_prev double, und_next double',
    'bday_cq': 'sym varchar, date int, n int, no_official int, official_quoted int, crossed int, ask0 int, still0 int, dup int',
}

EOD_COLS = '"open", high, low, "close", volume, "count", bid, ask, bid_size, ask_size'


def init(res):
    for t, c in SCHEMA.items():
        res.execute(TAIL.format(t=t, c=c))


def flags(items):
    """[(名, 条件, 幅度)] → 违反项列表表达式。"""
    return 'list_filter([' + ', '.join(f"case when {c} then {{'c': '{n}', 'm': ({m})::double}} end" for n, c, m in items) + '], lambda x: x is not null)'


def violations(con, sym, kind, src_sql, items, keycols='spec, src, date, exp, strike, cp', k=4):
    """src_sql 给出含 keycols 的行；数每日每项违反数写 vday，幅度最大的 k 个位置写 ex。"""
    con.execute(f"""create or replace temp table viol as select {keycols}, unnest({flags(items)}) f from ({src_sql}) where
                   {' or '.join('coalesce((' + c + '), false)' for _, c, _ in items)}""")
    con.execute(f"insert into res.vday select '{sym}', '{kind}', spec, src, date, f.c, count(*), max(f.m) from viol group by all")
    con.execute(f"""insert into res.ex select '{sym}', '{kind}', spec, f.c, date, exp, strike, cp, f.m from viol
                   qualify row_number() over (partition by spec, f.c order by f.m desc nulls last, date) <= {k}""")
    con.execute('drop table viol')


EOD_ITEMS = [
    ('null', 'open is null or high is null or low is null or close is null or volume is null or cnt is null or bid is null or ask is null or bid_size is null or ask_size is null or lt is null or created is null or exp is null or strike is null or cp is null', '1'),
    ('nan', 'isnan(open) or isnan(high) or isnan(low) or isnan(close) or isnan(bid) or isnan(ask) or isinf(open) or isinf(high) or isinf(low) or isinf(close) or isinf(bid) or isinf(ask)', '1'),
    ('neg_price', 'least(open, high, low, close, bid, ask) < 0', '-least(open, high, low, close, bid, ask)'),
    ('neg_size', 'least(volume, cnt, bid_size, ask_size) < 0', '-least(volume, cnt, bid_size, ask_size)'),
    ('high_lt_low', 'high < low', 'low - high'),
    ('open_out', 'volume > 0 and (open > high + 1e-9 or open < low - 1e-9)', 'greatest(open - high, low - open)'),
    ('close_out', 'volume > 0 and (close > high + 1e-9 or close < low - 1e-9)', 'greatest(close - high, low - close)'),
    ('vol0_px', 'volume = 0 and greatest(open, high, low, close) > 0', 'greatest(open, high, low, close)'),
    ('vol_px0', 'volume > 0 and least(open, high, low, close) <= 0', 'volume'),
    ('vol_cnt', '(volume > 0) <> (cnt > 0)', 'greatest(volume, cnt)'),
    ('cnt_gt_vol', 'cnt > volume and volume > 0', 'cnt - volume'),
    ('vol0_lt', 'volume = 0 and lt > 0', 'lt'),
    ('vol_lt0', 'volume > 0 and lt <= 0', 'volume'),
    ('lt_early', 'volume > 0 and lt > 0 and lt < 34200000', '34200000 - lt'),
    ('lt_late', 'volume > 0 and lt > 58500000 + 60000', 'lt - 58500000'),
    ('created_early', 'created < 46800000', '46800000 - created'),
    ('crossed', 'bid > ask and ask > 0', 'bid - ask'),
    ('bid_noask', 'bid > 0 and ask <= 0', 'bid'),
    ('bid_sz0', 'bid > 0 and bid_size = 0', 'bid'),
    ('ask_sz0', 'ask > 0 and ask_size = 0', 'ask'),
    ('exp_lt_date', 'exp < date', 'date - exp'),
    ('exp_weekend', 'isodow(d8(exp)) >= 6', 'isodow(d8(exp))'),
    ('dte_gt', 'fdte is not null and d8(exp) - d8(date) > fdte', 'd8(exp) - d8(date)'),
    ('date_tag', 'date // 100 < fa or date // 100 > fb', '1'),
    ('date_weekend', 'isodow(d8(date)) >= 6', '1'),
    ('symbol', "symbol <> usym", '1'),
    ('cp_bad', "cp not in ('C', 'P')", '1'),
    ('strike_bad', 'not strike > 0', '1'),
    ('px_tick', 'abs(bid * 100 - round(bid * 100)) > 1e-4 or abs(ask * 100 - round(ask * 100)) > 1e-4', '1'),
    ('absurd', 'greatest(open, high, low, close, bid, ask) > greatest(2 * nz(s), 20000)', 'greatest(open, high, low, close, bid, ask)'),
    ('put_bid_gt_k', "cp = 'P' and bid > strike", 'bid - strike'),
    ('call_bid_gt_s', "cp = 'C' and s > 0 and bid > s * 1.02 + 0.05", 'bid - s'),
    ('ask_lt_intr', "s > 0 and ask > 0 and d8(exp) - d8(date) between 1 and 45 and ask < (case when cp = 'C' then s - strike else strike - s end) - 0.02 * s - 0.05",
     "(case when cp = 'C' then s - strike else strike - s end) - ask"),
    ('close_gt_s', "cp = 'C' and s > 0 and volume > 0 and close > s * 1.1 + 0.1", 'close - s'),
    ('hi_lo_10x', 'volume > 0 and low > 0.5 and high > 20 * low', 'high / low'),
]

GK_COLS = ['delta', 'theta', 'vega', 'rho', 'epsilon', 'lambda', 'gamma', 'vanna', 'charm', 'vomma', 'veta', 'vera', 'speed', 'zomma', 'color',
           'ultima', 'd1', 'd2', 'dual_delta', 'dual_gamma', 'implied_volatility', 'iv_error']
GK_ITEMS = [
    ('g_null', ' or '.join(f'{c} is null' for c in GK_COLS) + ' or underlying_price is null', '1'),
    ('g_nan', ' or '.join(f'isnan({c})' for c in GK_COLS) + ' or isnan(underlying_price)', '1'),
    ('g_inf', ' or '.join(f'isinf({c})' for c in GK_COLS) + ' or isinf(underlying_price)', '1'),
    ('delta_rng', "(cp = 'C' and (delta < -1e-6 or delta > 1 + 1e-6)) or (cp = 'P' and (delta > 1e-6 or delta < -1 - 1e-6))", 'abs(delta)'),
    ('gamma_neg', 'gamma < -1e-9', '-gamma'),
    ('vega_neg', 'vega < -1e-9', '-vega'),
    ('iv_neg', 'implied_volatility < 0', '-implied_volatility'),
    ('iv_hi', 'implied_volatility > 5', 'implied_volatility'),
    ('iv0_quoted', 'implied_volatility = 0 and bid > 0 and ask > 0 and exp > date', 'ask'),
    ('iv0_otm', "implied_volatility = 0 and bid > 0 and ask > bid and exp > date and underlying_price > 0 and (bid + ask) / 2 > greatest(case when cp = 'C' then underlying_price - strike else strike - underlying_price end, 0) * 1.01 + 0.05", 'ask'),
    ('ask_quoted_delta0', "delta = 0 and bid > 0.1 and exp > date", 'bid'),
    ('delta_d1', "implied_volatility > 0 and abs(delta - (case when cp = 'C' then ncdf(d1) else ncdf(d1) - 1 end)) > 0.01",
     "abs(delta - (case when cp = 'C' then ncdf(d1) else ncdf(d1) - 1 end))"),
    ('d1d2_t', 'implied_volatility > 0 and exp > date and abs(pow((d1 - d2) / implied_volatility, 2) * 365 - (d8(exp) - d8(date))) > greatest(2, 0.03 * (d8(exp) - d8(date)))',
     'abs(pow((d1 - d2) / implied_volatility, 2) * 365 - (d8(exp) - d8(date)))'),
    ('und0', 'underlying_price <= 0', '1'),
    ('und_date', 'underlying_date <> date', 'abs(d8(underlying_date) - d8(date))'),
    ('exp_lt_date', 'exp < date', 'date - exp'),
    ('exp_weekend', 'isodow(d8(exp)) >= 6', '1'),
    ('dte_gt', 'fdte is not null and d8(exp) - d8(date) > fdte', 'd8(exp) - d8(date)'),
    ('date_tag', 'date // 100 < fa or date // 100 > fb', '1'),
    ('symbol', 'symbol <> usym', '1'),
    ('call_theta_pos', "cp = 'C' and theta > 1e-3", 'theta'),
    ('iv_err_big', 'abs(iv_error) > 0.1 and bid > 0 and ask > 0', 'abs(iv_error)'),
]


def load(con, sym, files, got):
    """文件登记 + 三张表：e（EOD）、o（OI）、g（Greeks EOD，视图，按需读列）。"""
    reg = []
    for i, p in enumerate(files):
        loc = got.get(p['path'])
        if loc:
            reg.append((i, loc[0], p['path'], p['kind'], p['spec'], p['root'], loc[1], loc[2], p['a'], p['b'], p['dte'], p['cover']))
    con.execute('create or replace temp table fm (fid int, file varchar, path varchar, kind varchar, spec varchar, root varchar, size bigint, hash varchar, fa int, fb int, fdte int, cover varchar)')
    if reg:
        con.executemany('insert into fm values (?,?,?,?,?,?,?,?,?,?,?,?)', reg)
    con.execute(f'alter table fm add column src varchar; update fm set src = {SRC}')
    bad = {}
    for fid, file, path, *_ in reg:
        try:
            sig = con.execute(f"select string_agg(name || ':' || coalesce(converted_type::varchar, type), ',' order by name) from parquet_schema('{file}') where type is not null").fetchone()[0]
            con.execute(f"insert into res.files select '{sym}', path, kind, spec, src, size, hash, null, null, null, null, ?, cover, null from fm where fid = {fid}", [sig])
        except Exception as e:  # noqa: BLE001
            bad[fid] = 1
            con.execute(f"insert into res.files select '{sym}', path, kind, spec, src, size, hash, null, null, null, null, null, cover, ? from fm where fid = {fid}", [str(e)[:300]])
    if bad:
        con.execute(f'delete from fm where fid in ({",".join(map(str, bad))})')
    return bad


def paths(con, kind, cond='true'):
    return [r[0] for r in con.execute(f"select file from fm where kind = '{kind}' and {cond} order by fid").fetchall()]


KEY5 = 'date, exp, strike, cp'


def run(con, u, got):
    sym = u['key'][1]
    load(con, sym, u['files'], got)
    con.execute('create or replace temp table px (date int, s double)')
    ge, go, gg = (paths(con, k, "src in ('extra', 'partial')") for k in ('eod', 'oi', 'greekseod'))
    if gg:
        greeks(con, sym, gg)
    if ge:
        eod(con, sym, ge)
    if go:
        oi(con, sym, go)
    if ge:
        cross(con, sym, bool(gg), bool(go))
    remapped(con, sym, bool(ge))
    closequote(con, sym, bool(ge))
    for t in ('e', 'o', 'gk', 'eb', 'ob', 'dx'):
        con.execute(f'drop table if exists {t}')


def filestat(con, tbl):
    con.execute(f"""update res.files f set rows = s.n, dmin = s.a, dmax = s.b, ndays = s.d from (
        select fm.path, count(*) n, min(date) a, max(date) b, count(distinct date) d from {tbl} t join fm using (fid) group by 1) s
        where f.path = s.path""")
    con.execute("update res.files set rows = 0 where rows is null and err is null and path in (select path from fm)")


def greeks(con, sym, files):
    cols = ', '.join(c if c != 'lambda' else '"lambda"' for c in GK_COLS)
    con.execute(f"""create or replace table gk as select fm.fid, fm.spec, fm.src, fm.fa, fm.fb, fm.fdte, '{sym}' usym, symbol, date::int date, expiration::int exp, strike,
        "right" cp, ms_of_day ms, "open", high, low, "close", volume, "count" cnt, bid, ask, bid_size, ask_size, {cols.replace('"lambda"', '"lambda" as "lambda"')},
        underlying_ms_of_day ums, underlying_price, underlying_date
        from read_parquet({lst(files)}, filename = true, union_by_name = true, hive_partitioning = false) r join fm on fm.file = r.filename where fm.cover is null""")
    filestat(con, 'gk')
    items = [(n, c.replace('lambda', '"lambda"'), m) for n, c, m in GK_ITEMS]
    violations(con, sym, 'gk', 'select * from gk', items)
    con.execute("""create or replace temp table dupk as select spec, src, date, exp, strike, cp, count(*) c from gk group by all having c > 1""")
    con.execute(f"insert into res.ex select '{sym}', 'gk', spec, 'dup', date, exp, strike, cp, c from dupk limit 5")
    con.execute(f"""insert into res.bday_gk select '{sym}', g.spec, g.src, g.date, g.n, iv0, delta0, noquote, und_n, und_min, und_max, ums_min, ums_max, ms_min, ms_max, r_med, r05, r95, nr, tgap, iverr, nz(d.k)
        from (select spec, src, date, count(*) n, count(*) filter (implied_volatility = 0) iv0, count(*) filter (delta = 0) delta0,
          count(*) filter (bid = 0 and ask = 0) noquote, count(distinct underlying_price) und_n, min(underlying_price) und_min, max(underlying_price) und_max,
          min(ums) ums_min, max(ums) ums_max, min(ms) ms_min, max(ms) ms_max,
          approx_quantile(ri, 0.5) r_med, approx_quantile(ri, 0.05) r05, approx_quantile(ri, 0.95) r95, count(ri) nr, approx_quantile(tg, 0.5) tgap,
          count(*) filter (abs(iv_error) > 0.05) iverr
          from (select *, case when implied_volatility > 0 and exp > date and underlying_price > 0 then pow((d1 - d2) / implied_volatility, 2) * 365 - (d8(exp) - d8(date)) end tg,
             case when implied_volatility > 0 and underlying_price > 0 and d8(exp) - d8(date) >= 20 and abs(d1) < 1.5 and strike > 0
               then (d1 * implied_volatility * sqrt((d8(exp) - d8(date)) / 365.0) - ln(underlying_price / strike)) / ((d8(exp) - d8(date)) / 365.0) - implied_volatility * implied_volatility / 2 end ri
             from gk) group by spec, src, date) g
        left join (select spec, src, date, count(*) k from dupk group by all) d using (spec, src, date)""")
    con.execute('insert into px select date, mode(underlying_price) from gk where underlying_price > 0 group by date')


def eod(con, sym, files):
    con.execute(f"""create or replace table e as select fm.fid, fm.spec, fm.src, fm.cover is not null cov, fm.fa, fm.fb, fm.fdte, '{sym}' usym, symbol, date::int date,
        expiration::int exp, strike, "right" cp, created_ms_of_day created, last_trade_ms_of_day lt, "open", high, low, "close", volume, "count" cnt,
        bid_size, bid_exchange, bid, bid_condition, ask_size, ask_exchange, ask, ask_condition
        from read_parquet({lst(files)}, filename = true, union_by_name = true, hive_partitioning = false) r join fm on fm.file = r.filename""")
    filestat(con, 'e')
    violations(con, sym, 'eod', 'select e.*, px.s from e left join px using (date) where not cov', EOD_ITEMS)
    con.execute('create or replace temp table dupk as select spec, src, date, exp, strike, cp, count(*) c from e where not cov group by all having c > 1')
    con.execute(f"insert into res.ex select '{sym}', 'eod', spec, 'dup', date, exp, strike, cp, c from dupk limit 5")
    con.execute(f"""insert into res.bday_eod select '{sym}', spec, src, date, n, nc, nexp, nvol, vol, cnt, noq, bid0, locked, c0, c1, lt1, dmax, nz(k) from (
        select spec, src, date, count(*) n, count(*) filter (cp = 'C') nc, count(distinct exp) nexp, count(*) filter (volume > 0) nvol, sum(volume) vol, sum(cnt) cnt,
        count(*) filter (bid = 0 and ask = 0) noq, count(*) filter (bid = 0 and ask > 0) bid0, count(*) filter (bid = ask and ask > 0) locked,
        min(created) c0, max(created) c1, max(lt) lt1, max(d8(exp) - d8(date)) dmax from e where not cov group by all)
        left join (select spec, src, date, count(*) k from dupk group by all) using (spec, src, date)""")
    covered(con, sym, 'e', 'date, exp, strike, cp, "open", high, low, "close", volume, cnt, bid, ask, bid_size, ask_size')
    xspec(con, sym, 'e', 'eod', '"open", high, low, "close", volume, cnt, bid, ask, bid_size, ask_size')
    best(con, 'e', 'eb', 'date, exp, strike, cp, src, "open", high, low, "close", volume, cnt, bid, ask, bid_size, ask_size')
    con.execute('create or replace table dx as select date, row_number() over (order by date)::int di from (select distinct date from eb)')


def best(con, tbl, out, cols):
    """每个来源取最宽规格的主文件行，去重后成一条连续时间线。"""
    con.execute(f"""create or replace table {out} as select distinct {cols} from {tbl} where not cov and (src, spec) in (
        select src, arg_max(spec, coalesce(fdte, 1000000)) from {tbl} where not cov group by src)""")


def covered(con, sym, tbl, cols):
    if not con.execute(f'select count(*) from {tbl} where cov').fetchone()[0]:
        con.execute(f"""insert into res.xcov select '{sym}', path, cover, 0, 0, 0, null, 0 from fm where cover is not null and kind = '{'eod' if tbl == 'e' else 'oi'}'""")
        return
    con.execute(f"""create or replace temp table hd as select fid, cov, spec, src, date, count(*) n, bit_xor(hash({cols})) h from {tbl}
        where (spec, src) in (select spec, src from fm where cover is not null) group by all""")
    con.execute(f"""insert into res.xcov select '{sym}', f.path, f.cover, count(c.date), count(*) filter (c.n = p.n and c.h = p.h), nz(sum(c.n)), sum(p.n), count(*) filter (c.date is not null and p.date is null)
        from fm f left join (select * from hd where cov) c using (fid) left join (select * from hd where not cov) p on p.spec = c.spec and p.src = c.src and p.date = c.date
        where f.cover is not null and f.kind = '{'eod' if tbl == 'e' else 'oi'}' group by f.path, f.cover""")


def xspec(con, sym, tbl, kind, cols):
    """窄规格（dte120）应是宽规格（dte3650）里 dte ≤ 120 的那部分，逐日先比行数与哈希，不同的再逐行比。"""
    specs = con.execute(f"select spec, max(fdte) d from {tbl} where not cov and src = 'extra' group by 1 order by d desc").fetchall()
    if len(specs) < 2:
        return
    wide = specs[0][0]
    t3 = 'hash("open", high, low, "close", volume, cnt) t, hash(bid, ask) q, hash(bid_size, ask_size) z' if kind == 'eod' else 'hash(oi) t, 0 q, 0 z'
    for narrow, nd in specs[1:]:
        con.execute(f"""create or replace temp table hn as select date, count(*) n, bit_xor(hash(exp, strike, cp, {cols})) h from {tbl} where not cov and src = 'extra' and spec = '{narrow}' group by 1""")
        con.execute(f"""create or replace temp table hw as select date, count(*) n, bit_xor(hash(exp, strike, cp, {cols})) h from {tbl} where not cov and src = 'extra' and spec = '{wide}' and d8(exp) - d8(date) <= {nd} group by 1""")
        con.execute("""create or replace temp table hb as select coalesce(a.date, b.date) date, nz(a.n) nn, nz(b.n) nw from hn a full join hw b on a.date = b.date
            where a.n is distinct from b.n or a.h is distinct from b.h""")
        if con.execute('select count(*) from hb').fetchone()[0]:
            con.execute(f"""create or replace temp table jd as select coalesce(a.date, b.date) date, coalesce(a.exp, b.exp) exp, coalesce(a.strike, b.strike) strike, coalesce(a.cp, b.cp) cp,
                a.date is null no_n, b.date is null no_w, a.h is distinct from b.h df, a.t is distinct from b.t dt, a.q is distinct from b.q dq, a.z is distinct from b.z dz from
                (select date, exp, strike, cp, hash({cols}) h, {t3} from {tbl} where not cov and src = 'extra' and spec = '{narrow}' and date in (select date from hb)) a full join
                (select date, exp, strike, cp, hash({cols}) h, {t3} from {tbl} where not cov and src = 'extra' and spec = '{wide}' and d8(exp) - d8(date) <= {nd} and date in (select date from hb)) b
                on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp""")
            con.execute(f"""insert into res.xspec select '{sym}', '{kind}', '{narrow}', '{wide}', date, any_value(nn), any_value(nw), count(*) filter (no_w), count(*) filter (no_n),
                count(*) filter (df and not no_n and not no_w), count(*) filter (dt and not no_n and not no_w), count(*) filter (dq and not no_n and not no_w), count(*) filter (dz and not no_n and not no_w), count(*) filter (no_w and exp < date) from jd join hb using (date) group by date""")
            con.execute(f"""insert into res.ex select '{sym}', 'x_{kind}', '{narrow}', case when no_w then 'xspec_only_narrow' when no_n then 'xspec_only_wide' else 'xspec_diff' end c, date, exp, strike, cp, 1
                from jd where df qualify row_number() over (partition by c order by date) <= 4""")


OI_ITEMS = [
    ('null', 'oi is null or ms is null or exp is null or strike is null or cp is null', '1'),
    ('neg_oi', 'oi < 0', '-oi'),
    ('ms_out', 'ms < 0 or ms > 86400000', 'ms'),
    ('ms_late', 'ms >= 34200000', 'ms'),
    ('exp_lt_date', 'exp < date', 'd8(date) - d8(exp)'),
    ('exp_lt_date7', 'd8(date) - d8(exp) > 7', 'd8(date) - d8(exp)'),
    ('exp_weekend', 'isodow(d8(exp)) >= 6', '1'),
    ('dte_gt', 'fdte is not null and d8(exp) - d8(date) > fdte', 'd8(exp) - d8(date)'),
    ('date_tag', 'date // 100 < fa or date // 100 > fb', '1'),
    ('date_weekend', 'isodow(d8(date)) >= 6', '1'),
    ('symbol', 'symbol <> usym', '1'),
    ('cp_bad', "cp not in ('C', 'P')", '1'),
    ('strike_bad', 'not strike > 0', '1'),
    ('huge_oi', 'oi > 20000000', 'oi'),
]


def oi(con, sym, files):
    con.execute(f"""create or replace table o as select fm.fid, fm.spec, fm.src, fm.cover is not null cov, fm.fa, fm.fb, fm.fdte, '{sym}' usym, symbol, date::int date,
        expiration::int exp, strike, "right" cp, ms_of_day ms, open_interest oi
        from read_parquet({lst(files)}, filename = true, union_by_name = true, hive_partitioning = false) r join fm on fm.file = r.filename""")
    filestat(con, 'o')
    violations(con, sym, 'oi', 'select * from o where not cov', OI_ITEMS)
    con.execute('create or replace temp table dupk as select spec, src, date, exp, strike, cp, count(*) c from o where not cov group by all having c > 1')
    con.execute(f"insert into res.ex select '{sym}', 'oi', spec, 'dup', date, exp, strike, cp, c from dupk limit 5")
    con.execute(f"""insert into res.bday_oi select '{sym}', spec, src, date, n, nexp, oi, oi0, a, b, nz(k) from (
        select spec, src, date, count(*) n, count(distinct exp) nexp, sum(oi) oi, count(*) filter (oi = 0) oi0, min(ms) a, max(ms) b from o where not cov group by all)
        left join (select spec, src, date, count(*) k from dupk group by all) using (spec, src, date)""")
    covered(con, sym, 'o', 'date, exp, strike, cp, oi')
    xspec(con, sym, 'o', 'oi', 'oi')
    best(con, 'o', 'ob', 'date, exp, strike, cp, src, oi')


def cross(con, sym, has_g, has_o):
    e = 'eb'
    years = [r[0] for r in con.execute('select distinct date // 10000 from (select date from dx' + (' union select date from gk' if has_g else '') + (' union select date from ob' if has_o else '') + ') order by 1').fetchall()]
    con.execute(f"""create or replace temp table arb as select 'x' spec, src, date, exp, strike, cp, bid, ask, lead(bid) over w nb, lead(ask) over w na, lead(strike) over w nk
        from {e} where bid > 0 and ask > 0 and exp > date window w as (partition by date, exp, cp order by strike)""")
    violations(con, sym, 'eod', 'select * from arb where nk is not null', [
        ('vert', "(cp = 'C' and nb > ask * 1.02 + 0.05) or (cp = 'P' and bid > na * 1.02 + 0.05)", "case when cp = 'C' then nb - ask else bid - na end"),
        ('vert_slope', "(cp = 'C' and bid - na > (nk - strike) * 1.02 + 0.05) or (cp = 'P' and nb - ask > (nk - strike) * 1.02 + 0.05)",
         "case when cp = 'C' then bid - na - (nk - strike) else nb - ask - (nk - strike) end")])
    con.execute('drop table arb')
    # 平价推的标的价：dte 3–60 里最近的到期，C、P 中间价最接近的行权价
    con.execute(f"""create or replace temp table par as with q as (select date, exp, strike, cp, (bid + ask) / 2 m, (ask - bid) / 2 h from {e} where bid > 0 and ask > bid and d8(exp) - d8(date) between 3 and 60),
        j as (select c.date, c.exp, c.strike, c.m cm, p.m pm, c.h + p.h hs from q c join q p on c.date = p.date and c.exp = p.exp and c.strike = p.strike and c.cp = 'C' and p.cp = 'P'),
        x as (select date, exp, count(*) k from j group by all having k >= 3), y as (select date, min(exp) exp from x group by 1)
        select date, arg_min(strike + cm - pm, abs(cm - pm)) s, arg_min(hs, abs(cm - pm)) hs, any_value(exp) exp, count(*) k from j join y using (date, exp) group by date""")
    con.execute('create or replace temp table xb as select date, di from dx')
    # 连续性：合约在前后交易日都在、中间缺
    con.execute(f"""create or replace temp table hole as with k as (select di, exp, strike, cp, lead(di) over (partition by exp, strike, cp order by di) nx from {e} join dx using (date)),
        h as (select di, nx, nx - di - 1 g, exp, strike, cp from k where nx - di > 1)
        select unnest(generate_series(di + 1, nx - 1)) di, g, exp, strike, cp from h""")
    con.execute(f"insert into res.ex select '{sym}', 'eod', 'x', 'hole', date, exp, strike, cp, g from hole join dx using (di) where g = 1 limit 6")
    con.execute(f"""create or replace temp table cp2 as with a as (select dx.di, exp, strike, cp, volume v, cnt c, "close" cl, bid, ask, bid_size bz, ask_size az from {e} join dx using (date)),
        b as (select *, lag(di) over w pdi, lag(v) over w pv, lag(c) over w pc, lag(cl) over w pcl, lag(bid) over w pb, lag(ask) over w pa, lag(bz) over w pbz, lag(az) over w paz from a window w as (partition by exp, strike, cp order by di))
        select di, count(*) filter (pv > 0 and v > 0) nv2, count(*) filter (pv > 0 and pv = v and pc = c and pcl = cl and pb = bid and pa = ask) nc,
        count(*) filter (pb > 0 and bid > 0) nq, count(*) filter (pb > 0 and pb = bid and pa = ask and pbz = bz and paz = az) nqc from b where pdi = di - 1 group by 1""")
    if has_g:
        con.execute('create or replace temp table gx (date int, b int, oe int, og int)')
        for y in years:
            con.execute(f"""create or replace temp table gj as select coalesce(a.date, b.date) date, coalesce(a.exp, b.exp) exp, coalesce(a.strike, b.strike) strike, coalesce(a.cp, b.cp) cp,
                a.date is null no_e, b.date is null no_g, a.bid ab, b.bid bb, a.ask aa, b.ask ba, a.volume av, b.volume bv, a.cnt ac, b.cnt bc, a."close" acl, b."close" bcl,
                a."open" ao, b."open" bo, a.high ah, b.high bh, a.low al, b.low bl, a.bid_size asz, b.bid_size bsz, a.ask_size asa, b.ask_size bsa
                from (select * from {e} where date // 10000 = {y}) a full join (select distinct date, exp, strike, cp, "open", high, low, "close", volume, cnt, bid, ask, bid_size, ask_size from gk where date // 10000 = {y}) b
                on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp""")
            violations(con, sym, 'x_eg', "select 'x' spec, case when date >= 20261201 then 'partial' else 'extra' end src, * from gj", [
                ('eg_bid', 'not no_e and not no_g and ab <> bb', 'abs(ab - bb)'), ('eg_ask', 'not no_e and not no_g and aa <> ba', 'abs(aa - ba)'),
                ('eg_vol', 'not no_e and not no_g and av <> bv', 'abs(av - bv)'), ('eg_cnt', 'not no_e and not no_g and ac <> bc', 'abs(ac - bc)'),
                ('eg_close', 'not no_e and not no_g and acl <> bcl', 'abs(acl - bcl)'), ('eg_ohl', 'not no_e and not no_g and (ao <> bo or ah <> bh or al <> bl)', 'abs(ah - bh)'),
                ('eg_size', 'not no_e and not no_g and (asz <> bsz or asa <> bsa)', '1'), ('eg_only_e', 'no_g and exp > date', 'nz(av)'), ('eg_only_e_exp', 'no_g and exp = date', 'nz(av)'), ('eg_only_g', 'no_e', 'nz(bv)')])
            con.execute('insert into gx select date, count(*) filter (not no_e and not no_g) b, count(*) filter (no_g) oe, count(*) filter (no_e) og from gj group by 1')
            con.execute('drop table gj')
    else:
        con.execute('create or replace temp table gx (date int, b int, oe int, og int)')
    if has_o:
        con.execute(f"""create or replace temp table fd as select exp, strike, cp, min(date) f from {e} group by all""")
        con.execute('create or replace temp table ox (date int, b int, oe int, oen int, oev int, oo int)')
        for y in years:
            con.execute(f"""create or replace temp table oj as select coalesce(a.date, b.date) date, coalesce(a.exp, b.exp) exp, coalesce(a.strike, b.strike) strike, coalesce(a.cp, b.cp) cp,
                a.date is null no_e, b.date is null no_o, nz(a.volume) v, nz(b.oi) oi from (select * from {e} where date // 10000 = {y}) a full join (select * from ob where date // 10000 = {y}) b on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp""")
            con.execute("""insert into ox select date, count(*) filter (not no_e and not no_o) b, count(*) filter (no_o) oe, count(*) filter (no_o and fd.f = date) oen,
                count(*) filter (no_o and v > 0 and fd.f < date) oev, count(*) filter (no_e and exp >= date) oo from oj left join fd using (exp, strike, cp) group by 1""")
            con.execute(f"""insert into res.ex select '{sym}', 'x_eo', 'x', case when no_o then 'eo_only_e' else 'eo_only_o' end c, date, exp, strike, cp, greatest(v, oi) from oj left join fd using (exp, strike, cp)
                where (no_o and v > 0 and f < date) or (no_e and exp >= date and oi > 0) qualify row_number() over (partition by c order by greatest(v, oi) desc) <= 4""")
            con.execute('drop table oj')
        # 持仓增量不能超过当天成交量：三种日期假设各数一遍
        con.execute(f"""create or replace temp table oo as select di, exp, strike, cp, any_value(oi) oi from ob join dx using (date) group by all""")
        con.execute(f"""create or replace temp table vv as select di, exp, strike, cp, any_value(volume) v from {e} join dx using (date) group by all""")
        con.execute("""create or replace temp table zz as select di, exp, strike, cp, max(oi) oi, max(v) v from (select di, exp, strike, cp, oi, null::bigint v from oo union all select di, exp, strike, cp, null::int oi, v from vv) group by all""")
        con.execute('drop table oo; drop table vv')
        con.execute("""create or replace temp table dj as select di + 1 di, exp, strike, cp, noi - oi inc, v v0, nv v1, case when pdi = di - 1 then pv end v2 from (
            select *, lead(di) over w ndi, lead(oi) over w noi, lead(v) over w nv, lag(di) over w pdi, lag(v) over w pv from zz window w as (partition by exp, strike, cp order by di)) where ndi = di + 1 and oi is not null and noi is not null and v is not null""")
        con.execute(f"""insert into res.bday_doi select '{sym}', date, count(*), count(*) filter (inc = 0), count(*) filter (inc > 0), count(*) filter (v0 > 0), count(*) filter (inc > 0 and inc > v0),
            count(*) filter (inc > 0 and inc > v1), count(*) filter (inc > 0 and inc > v2), nz(sum(inc - v0) filter (inc > 0 and inc > v0)) from dj join dx using (di) group by date""")
        con.execute(f"""insert into res.ex select '{sym}', 'x_eo', 'x', 'doi_gt_vol', date, exp, strike, cp, inc - v0 from dj join dx using (di) where inc > v0 and inc > 0 order by inc - v0 desc limit 6""")
        for t in ('zz', 'dj', 'fd'):
            con.execute(f'drop table {t}')
    else:
        con.execute('create or replace temp table ox (date int, b int, oe int, oen int, oev int, oo int)')
    con.execute(f"""insert into res.bday_x select '{sym}', dx.date, dx.di, par.s, par.hs, d8(par.exp) - d8(par.date), par.k, px.s, gx.b, gx.oe, gx.og, ox.b, ox.oe, ox.oen, ox.oev, ox.oo,
        nz(h1.k), nz(hm.k), cp2.nv2, cp2.nc, cp2.nq, cp2.nqc from dx left join par using (date) left join px using (date) left join gx using (date) left join ox using (date)
        left join (select di, count(*) k from hole where g = 1 group by 1) h1 using (di) left join (select di, count(*) k from hole where g > 1 group by 1) hm using (di) left join cp2 using (di)""")
    # Greeks / 持仓量有、EOD 没有的整天
    con.execute(f"insert into res.vday select '{sym}', 'x_eg', 'x', 'all', date, 'day_only_g', og, og from gx where date not in (select date from dx)")
    con.execute(f"insert into res.vday select '{sym}', 'x_eo', 'x', 'all', date, 'day_only_o', oo, oo from ox where date not in (select date from dx)")


def remapped(con, sym, has_e):
    for kind in ('eod', 'oi', 'greekseod'):
        fs = paths(con, kind, "src = 'remapped'")
        if not fs:
            continue
        extra = ', underlying_price up' if kind == 'greekseod' else ', null::double up'
        con.execute(f"""create or replace temp table rm as select fm.path, symbol, date::int date, expiration::int exp, strike, "right" cp{extra} from read_parquet({lst(fs)}, filename = true, union_by_name = true, hive_partitioning = false) r
            join fm on fm.file = r.filename""")
        con.execute("""update res.files f set rows = s.n, dmin = s.a, dmax = s.b, ndays = s.d from (select path, count(*) n, min(date) a, max(date) b, count(distinct date) d from rm group by 1) s where f.path = s.path""")
        tbl = {'eod': 'e', 'oi': 'o', 'greekseod': 'gk'}[kind]
        ok = con.execute(f"select count(*) from duckdb_tables() where table_name = '{tbl}'").fetchone()[0]
        off = f"(select date, count(*) n from {tbl} where src = 'extra' group by 1)" if ok else '(select 0 date, 0 n where false)'
        if has_e:
            con.execute(f"""insert into res.bday_rm with d as (select distinct date from rm), nb as (select d.date, max(dx.date) filter (dx.date < d.date) p, min(dx.date) filter (dx.date > d.date) q from d, dx group by 1),
                r as (select distinct date, exp, strike, cp from rm),
                pv as (select r.date, count(*) k from r join nb using (date) join (select distinct date p, exp, strike, cp from eb) z on z.p = nb.p and z.exp = r.exp and z.strike = r.strike and z.cp = r.cp group by 1),
                nx as (select r.date, count(*) k from r join nb using (date) join (select distinct date q, exp, strike, cp from eb) z on z.q = nb.q and z.exp = r.exp and z.strike = r.strike and z.cp = r.cp group by 1)
                select '{sym}', '{kind}', a.date, a.codes, a.n, nz(o.n), a.n - a.u, nz(pv.k), nz(nx.k), a.up, s1.s, s2.s from
                (select date, string_agg(distinct symbol, ',') codes, count(*) n, count(distinct (exp, strike, cp)) u, mode(up) up from rm group by 1) a left join {off} o using (date)
                left join nb using (date) left join pv using (date) left join nx using (date) left join px s1 on s1.date = nb.p left join px s2 on s2.date = nb.q""")


def closequote(con, sym, has_e):
    fs = [r[0] for r in con.execute("select file from fm where src = 'rebuilt' and path like '%closequote%'").fetchall()]
    if not fs or not has_e:
        return
    con.execute(f"""create or replace temp table cq as select filename, date::int date, expiration::int exp, strike, "right" cp, bid, ask from read_parquet({lst(fs)}, filename = true, union_by_name = true, hive_partitioning = false)""")
    con.execute("""update res.files f set rows = s.n, dmin = s.a, dmax = s.b, ndays = s.d from (select fm.path, count(*) n, min(date) a, max(date) b, count(distinct date) d from cq join fm on fm.file = cq.filename group by 1) s where f.path = s.path""")
    con.execute(f"""insert into res.bday_cq with u as (select date, exp, strike, cp, count(*) c, any_value(bid) bid, any_value(ask) ask from cq group by all),
        t as (select distinct date from u), z as (select date, count(*) k from eb where date in (select date from t) and bid = 0 and ask = 0 and not exists (select 1 from u where u.date = eb.date and u.exp = eb.exp and u.strike = eb.strike and u.cp = eb.cp) group by 1)
        select '{sym}', u.date, count(*), count(*) filter (eb.date is null), count(*) filter (eb.ask > 0 or eb.bid > 0), count(*) filter (u.bid > u.ask and u.ask > 0), count(*) filter (u.ask <= 0), nz(any_value(z.k)), sum(u.c - 1)
        from u left join eb on u.date = eb.date and u.exp = eb.exp and u.strike = eb.strike and u.cp = eb.cp left join z on z.date = u.date group by u.date""")
    # 补上收盘报价以后再查一遍：交叉、套利、与标的价矛盾
    con.execute("create or replace temp table arb as select 'closequote' spec, 'rebuilt' src, date, exp, strike, cp, bid, ask, lead(bid) over w nb, lead(ask) over w na, lead(strike) over w nk, px.s s from cq left join px using (date) where bid > 0 and ask > 0 and exp > date window w as (partition by date, exp, cp order by strike)")
    violations(con, sym, 'cq', 'select * from arb', [
        ('crossed', 'bid > ask', 'bid - ask'),
        ('vert', "nk is not null and ((cp = 'C' and nb > ask * 1.02 + 0.05) or (cp = 'P' and bid > na * 1.02 + 0.05))", "case when cp = 'C' then nb - ask else bid - na end"),
        ('put_bid_gt_k', "cp = 'P' and bid > strike", 'bid - strike'), ('call_bid_gt_s', "cp = 'C' and s > 0 and bid > s * 1.02", 'bid - s')])
