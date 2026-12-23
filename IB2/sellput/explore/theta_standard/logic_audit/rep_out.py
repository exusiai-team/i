"""把要交付的完整清单逐行打到日志（制表符分隔，行首是清单名）。只有标的、日期、键与计数，不含报价。"""
import sys

from report_util import db

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None


def out(tag, sql, cap=60000):
    if part is not None and tag not in part:
        return
    try:
        cur = con.execute(sql)
        print('#' + tag + '\t' + '\t'.join(d[0] for d in cur.description))
        n = 0
        for r in cur.fetchmany(cap):
            print(tag + '\t' + '\t'.join('' if x is None else f'{x:.6g}' if isinstance(x, float) else str(x) for x in r))
            n += 1
        print(f'#{tag} 共 {n} 行', flush=True)
    except Exception as e:  # noqa: BLE001
        print('出错', tag, type(e).__name__, str(e)[:300], flush=True)


con.execute("create view ue as select sym, date, max(n) n, max(vol) vol, max(nvol) nvol, max(noquote) nq, min(cr_min) c0, max(cr_max) c1 from bday_eod where src in ('extra', 'partial') group by 1, 2")
con.execute("create table td as select date from ue group by 1 having count(*) > 200")
con.execute("create table ti as select date, row_number() over (order by date)::int i from td")
con.execute("create table u as select sym, date, max(und) und, any_value(s_par) sp, any_value(par_hs) hs from bday_x where und > 0 group by 1, 2")
con.execute("create table w as select u.*, i, lag(und) over w p, lead(und) over w q from u join ti using (date) window w as (partition by sym order by date)")
out('FILES', "select src, kind, spec, count(*) files, sum(rows)::bigint nrows, sum(size)::bigint bytes, count(err) errs, count(distinct sym) syms, min(dmin) a, max(dmax) b from files group by all order by 2, 1, 3")
out('UNITERR', "select key, err from unit where err is not null")
out('FILEERR', "select path, err from files where err is not null")
out('CHK', "select kind, chk, src, sum(n)::bigint n, count(distinct sym) syms, count(distinct (sym, date)) sdays, max(mag) mag, min(date) a, max(date) b from vday group by all order by 1, 4 desc")
out('ZQ', "select ue.sym, ue.date, n, nq, vol from ue left join (select distinct sym, date from bday_cq) cq using (sym, date) where n >= 20 and nq > 0.5 * n and date <> 20190202 and cq.sym is null order by 1, 2")
out('ZQOK', "select sym, date // 100 ym, count(*) d, sum(n)::bigint n, sum(crossed)::bigint cr, sum(still0)::bigint left0 from bday_cq group by all order by 1, 2")
out('CROSS', "select sym, date, src, sum(n)::bigint n, max(mag) mag from vday where kind = 'eod' and chk = 'crossed' group by all order by 2, 1")
out('OIDUP', "select sym, date, spec, dup, n from bday_oi where dup > 0 order by 2, 1, 3")
out('EXPLT', "select sym, date, kind, sum(n)::bigint n, max(mag) late from vday where chk = 'exp_lt_date' and kind in ('eod', 'gk') group by all order by 2, 1, 3")
out('UND0', "select sym, date, sum(n)::bigint n from vday where kind = 'gk' and chk = 'und0' group by all order by 1, 2")
out('UNDBAD', "select sym, date, und / p vs_prev, und / q vs_next, und / sp vs_parity from w where sp > 0 and abs(sp / und - 1) > 0.15 and abs(sp - und) > 3 * hs and sym not in ('VIX', 'VIXW') order by 1, 2")
out('OIPART', """with o as (select sym, date, max(n) n from bday_oi where src in ('extra', 'partial') group by 1, 2), a as (select o.sym, date, o.n, e.n en, median(o.n) over (partition by o.sym order by date rows between 5 preceding and 1 preceding) p, median(o.n) over (partition by o.sym order by date rows between 1 following and 5 following) q, lag(e.n) over (partition by o.sym order by date) ep from o left join ue e using (sym, date))
    select sym, date, n, p usual from a where p >= 60 and q >= 60 and n < 0.5 * least(p, q) and en > 0.7 * ep and date in (20180904, 20200811) order by 2, 4 desc""")
out('REUSE', """with p as (select distinct sym, date from ue), a as (select sym, date, i, lag(date) over (partition by sym order by date) pd, lag(i) over (partition by sym order by date) pi from p join ti using (date))
    select a.sym, pd last_day, a.date again, i - pi - 1 gap, u2.und / u1.und ratio from a left join u u1 on u1.sym = a.sym and u1.date = pd left join u u2 on u2.sym = a.sym and u2.date = a.date where i - pi > 40 order by gap desc""")
out('CREATED', "select date, count(*) syms, sum(n)::bigint n, min(c0) / 3600000.0 a, max(c0) / 3600000.0 b from ue where c1 < 57500000 and date in (select date from td) group by 1 order by 1")
out('ZEROVOL', "select date, count(*) syms, sum(n)::bigint n, sum(vol)::bigint vol from ue where date in (20161010, 20170626) group by 1 order by 1")
out('NOTRADEDAY', "select date, count(*) syms, sum(n)::bigint n, string_agg(sym, ' ' order by sym)[1:80] eg from ue where date not in (select date from td) group by 1 order by 1")
out('XSPEC', "select kind, date, count(distinct sym) syms, sum(only_n - only_n_exp)::bigint only_narrow, sum(only_w)::bigint only_wide, sum(diff)::bigint diff, sum(d_trade)::bigint d_trade, sum(d_quote)::bigint d_quote, sum(d_size)::bigint d_size from xspec where diff + only_w + only_n - only_n_exp > 0 group by all order by 1, 2")
out('RMDUP', "select sym, date, kind, codes, n, dup from bday_rm where dup > 0 or not regexp_matches(codes, '^(' || sym || '[0-9],?)+$') order by 2, 1")
# 盘中
out('Q1EOD', """select sym, date // 100 ym, sum(nboth)::bigint nb, sum(eq16)::bigint eq16, sum(eq1615)::bigint eq1615, sum(e_noq)::bigint enoq, sum(e0_q)::bigint e0q from bday_qe where spec like '%dte45' and src in ('extra', 'partial') group by all order by 1, 2""")
out('Q1BADDAY', "select sym, date, nboth, eq16, eq1615, e_noq from bday_qe where spec like '%dte45' and nboth >= 50 and greatest(eq16, eq1615) < 0.5 * nboth order by 2, 1")
out('GRID', "select kind, sym, date, cds, nfull, nmode, noff from bday_q where kind <> 'tq' and cds > nfull and date in (select date from td) order by 1, 3, 2", 30000)
out('FROZEN', "select sym, date, frun, frun_start / 3600000.0 h, cds from bday_q where kind = 'quote_1m' and frun >= 5 and cds >= 300 order by 2, 1", 30000)
out('TQEOD', "select sym, date, tvol, evol, nboth, only_e, only_t from bday_te where greatest(tvol, evol) > 500 and least(tvol, evol) < 0.8 * greatest(tvol, evol) order by 2, 1", 30000)
out('IVQ', "select kind, chk, sum(cds)::bigint cds, sum(nrows)::bigint nrows, count(distinct sym) syms, count(distinct (sym, date)) sdays, max(mag) mag, min(date) a, max(date) b from vq group by all order by 1, 4 desc")
