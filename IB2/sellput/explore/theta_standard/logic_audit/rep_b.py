"""盘中全量结果的逐类归因。只打印计数与位置。"""
import sys

from report_util import db, show

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None
HALF = "(20161125,20170703,20171124,20180703,20181123,20181224,20190703,20191129,20191224,20201127,20201224,20211126,20221125,20230703,20231124,20240703,20241129,20241224,20250703,20251128,20251224,20261127,20261224)"
con.execute("create table liq as select sym, date // 10000 y, median(cds) c from bday_q where kind = 'quote_1m' group by all")


def sec(k):
    return part is None or k in part


if sec('base'):
    show(con, '单元', "select count(*) n, sum(files) files, sum(bytes) / 1e9 gb, sum(sec) / 3600 h, count(err) errs from unit")
    show(con, '单元出错', 'select key, err from unit where err is not null', 60)
    show(con, '文件', "select src, kind, spec, count(*) files, sum(rows) nrows, count(cover) covered, count(err) errs, count(distinct sig) sigs, count(*) filter (rows = 0) empty, count(distinct sym) syms, min(dmin), max(dmax) from files group by all order by 2, 1, 3")
    show(con, '读不开的文件', 'select path, err from files where err is not null', 30)
    show(con, 'vq 总量', "select kind, chk, src, sum(cds) cds, sum(nrows) nrows, count(distinct sym) syms, count(distinct (sym, date)) sdays, max(mag) mag, min(date), max(date) from vq group by all order by 1, 5 desc", 200)
if sec('years'):
    show(con, 'vq 按年', "select kind, chk, date // 10000 y, sum(cds) cds, sum(nrows) nrows, count(distinct sym) syms, count(distinct (sym, date)) sdays from vq where src = 'extra' group by all order by 1, 2, 3", 600)
if sec('top'):
    show(con, '每项最集中的标的', "select * from (select kind, chk, sym, sum(cds) cds, sum(nrows) nrows, count(distinct date) d, min(date), max(date), max(mag) mag from vq where src = 'extra' group by all) qualify row_number() over (partition by kind, chk order by nrows desc) <= 5 order by kind, chk, nrows desc", 400)
if sec('topday'):
    show(con, '每项最集中的日子', "select * from (select kind, chk, date, sum(cds) cds, sum(nrows) nrows, count(distinct sym) syms, string_agg(distinct sym, ',')[1:60] eg from vq where src = 'extra' group by all) qualify row_number() over (partition by kind, chk order by nrows desc) <= 6 order by kind, chk, nrows desc", 400)
if sec('grid'):
    show(con, '每天行数的众数', "select kind, spec, nmode, count(*) sdays, count(distinct sym) syms, min(date), max(date) from bday_q where kind <> 'tq' group by all order by 1, 2, 4 desc", 60)
    show(con, '合约·日行数不满', "select kind, spec, date // 10000 y, sum(cds) cds, sum(cds - nfull) notfull, sum(noff) noff, count(*) filter (nvar > 1) nvar_days from bday_q where kind <> 'tq' group by all having sum(cds - nfull) > 0 order by 1, 2, 3", 60)
    show(con, '行数不满的日子', "select kind, date, count(*) syms, sum(cds) cds, sum(cds - nfull) bad, any_value(nmode), string_agg(sym, ',')[1:80] from bday_q where kind <> 'tq' and cds > nfull group by 1, 2 order by 5 desc", 60)
if sec('frozen'):
    show(con, '全标的报价静止 ≥ 5 分钟（平时 ≥ 300 个合约的标的，1 分钟报价，不含半日市 13:00 以后）', f"""select date, count(*) syms, max(frun) longest, min(frun_start) / 3600000.0 st, string_agg(sym || ':' || frun || '@' || round(frun_start / 3600000.0, 2), ',' order by frun desc)[1:200] eg
        from bday_q join liq on liq.sym = bday_q.sym and liq.y = date // 10000 where kind = 'quote_1m' and spec like '%dte45' and liq.c >= 300 and frun >= 5 and not (date in {HALF} and frun_start >= 46000000) group by 1 order by 2 desc, 3 desc""".replace('string_agg(sym', 'string_agg(bday_q.sym'), 100)
    show(con, '1 秒：静止 ≥ 60 秒', f"""select date, count(*) syms, max(frun) longest, string_agg(sym || ':' || frun || '@' || round(frun_start / 3600000.0, 2), ',' order by frun desc)[1:200] eg from bday_q where kind = 'quoteb_1s' and sym in ('SPY', 'QQQ', 'SPXW', 'IWM', 'NVDA', 'TSLA', 'AAPL') and frun >= 60 and not (date in {HALF} and frun_start >= 46000000) group by 1 order by 2 desc, 3 desc""", 80)
    show(con, '半日市收盘以后有没有停', f"select date, count(*) syms, count(*) filter (frun_start between 46000000 and 48000000) ok, median(frun_start) / 3600000.0, median(frun) from bday_q where kind = 'quote_1m' and spec like '%dte45' and date in {HALF} group by 1 order by 1", 40)
    show(con, '整分钟全部合约没有报价（09:31 后）', "select date, count(*) syms, max(allzero) mx, string_agg(sym || ':' || allzero, ',' order by allzero desc)[1:120] from bday_q where kind = 'quote_1m' and allzero > 3 group by 1 order by 2 desc", 60)
    show(con, '全天没有有效报价的合约·日', "select kind, date // 10000 y, sum(cds) cds, sum(novalid) nov, sum(late_first) late, count(*) filter (novalid > 0.5 * cds) half_days from bday_q where kind in ('quote_1m', 'quoteb_1s') group by all order by 1, 2", 40)
    show(con, '过半合约全天没有报价的标的·日', "select kind, date, count(*) syms, sum(novalid) nov, sum(cds) cds, string_agg(sym, ',')[1:100] from bday_q where kind in ('quote_1m', 'quoteb_1s') and novalid > 0.5 * cds group by all order by 4 desc", 60)
if sec('eod'):
    ix = "('RUT','RUTW','SPX','SPXW','VIX','NDX','NDXP','XND','QQQ','SPY','IWM','GLD','XLF')"
    show(con, '1 分钟与 EOD（16:15 收的 13 只看 16:15，其余看 16:00）', f"select sym in {ix} idx, spec, src, date // 10000 y, sum(nboth) nb, sum(only_e) oe, sum(only_e_vol) oev, sum(only_q) oq, sum(eq16) / sum(nboth) eq16, sum(eq1615) / sum(nboth) eq1615, sum(far16) / sum(nboth) far16, sum(far1615) / sum(nboth) far1615, sum(e0_q) e0q, sum(e_q0) eq0, sum(e_noq) enq from bday_qe group by all order by 1, 2, 3, 4", 100)
    show(con, 'EOD 收盘报价为 0、1 分钟却有报价 的日子', "select date, count(distinct sym) syms, sum(e0_q) n, sum(nboth) nb, string_agg(distinct sym, ',')[1:100] from bday_qe where spec like '%dte45' and e0_q > 0.3 * nboth and nboth > 20 group by 1 order by 3 desc", 80)
    show(con, '同上按标的', "select sym, count(*) d, sum(e0_q) n, min(date), max(date) from bday_qe where spec like '%dte45' and e0_q > 0.3 * nboth and nboth > 20 group by 1 order by 3 desc", 60)
    show(con, '收盘报价对不上（按各自收盘时点相同的比例 < 60%）的日子', f"select date, count(*) syms, sum(nboth) nb, avg(greatest(eq16, eq1615) / nboth) eq, string_agg(sym, ',' order by nboth desc)[1:100] from bday_qe where spec like '%dte45' and nboth > 50 and greatest(eq16, eq1615) < 0.6 * nboth and e_noq < 0.3 * nboth group by 1 order by 2 desc", 80)
    show(con, '同上按标的·年', f"select sym, date // 10000 y, count(*) d, avg(greatest(eq16, eq1615) / nboth) eq from bday_qe where spec like '%dte45' and nboth > 50 and greatest(eq16, eq1615) < 0.6 * nboth and e_noq < 0.3 * nboth group by all order by 3 desc", 60)
    show(con, 'EOD 有、1 分钟没有的合约最多的日子', "select date, count(*) filter (only_e > 0) syms, sum(only_e) oe, sum(only_e_vol) oev, sum(nboth) nb, string_agg(sym || ':' || only_e, ',' order by only_e desc)[1:120] from bday_qe where spec like '%dte45' group by 1 having sum(only_e) > 0 order by 3 desc", 60)
    show(con, '1 分钟有、EOD 没有', "select date, count(*) filter (only_q > 0) syms, sum(only_q) oq, sum(nboth) nb, string_agg(sym || ':' || only_q, ',' order by only_q desc)[1:120] from bday_qe where spec like '%dte45' group by 1 having sum(only_q) > 0 order by 3 desc", 60)
if sec('tq'):
    show(con, '逐笔与 EOD', "select src, date // 10000 y, sum(nboth) nb, sum(only_e) oe, sum(only_e_vol) oev, sum(only_t) ot, sum(only_t_vol) otv, sum(vol_eq) / sum(nboth) veq, sum(t_gt) tgt, sum(t_lt) tlt, sum(cnt_eq) / sum(nboth) ceq, sum(hi_out) hio, sum(lo_out) loo, sum(hi_eq) / sum(nboth) hieq, sum(last_eq) / sum(nboth) leq, sum(first_eq) / sum(nboth) feq, sum(tvol) / 1e6 tv, sum(evol) / 1e6 ev, sum(tcnt) / 1e6 tc, sum(ecnt) / 1e6 ec from bday_te group by all order by 1, 2", 40)
    show(con, '成交量差最多的标的', "select sym, sum(nboth) nb, sum(only_e) oe, sum(only_e_vol) oev, sum(t_lt) tlt, sum(t_gt) tgt, sum(tvol) / sum(evol) r, sum(vol_eq) / sum(nboth) veq from bday_te group by 1 order by abs(sum(tvol) / sum(evol) - 1) desc", 80)
    show(con, '逐笔总量不到 EOD 八成的日子', "select date, count(*) syms, sum(tvol) tv, sum(evol) ev, string_agg(sym || ':' || round(tvol / evol, 2), ',' order by evol desc)[1:160] from bday_te where evol > 1000 and tvol < 0.8 * evol group by 1 order by 2 desc, 4 desc", 80)
    show(con, 'EOD 有成交、逐笔整天没有', "select date, count(*) syms, sum(evol) ev, string_agg(sym, ',')[1:160] from bday_te where evol > 100 and tvol = 0 group by 1 order by 2 desc", 60)
    show(con, '逐笔有成交、EOD 整天没有', "select date, count(*) syms, sum(tvol) tv, string_agg(sym, ',')[1:160] from bday_te where evol = 0 and tvol > 0 group by 1 order by 2 desc", 60)
    show(con, '条件代码', "select condition, sum(n) n, sum(vol) vol, sum(out_n) out_n, min(ym), max(ym) from cond where spec like '%None' group by all order by n desc", 80)
if sec('x'):
    show(con, '窄规格与宽规格', "select kind, narrow, wide, date // 10000 y, count(*) d, sum(n_narrow) n, sum(only_n) on_, sum(only_w) ow, sum(diff) diff, count(distinct sym) filter (only_n + only_w + diff > 0) syms from xq group by all order by 1, 2, 4", 60)
    show(con, '不同的日子', "select kind, date, count(distinct sym) syms, sum(only_n) on_, sum(only_w) ow, sum(diff) diff, string_agg(distinct sym, ',')[1:100] from xq where only_n + only_w + diff > 0 group by all order by sum(xq.only_n) + sum(xq.only_w) + sum(xq.diff) desc", 60)
    show(con, '1 秒与 1 分钟', "select spec, src, date // 10000 y, count(*) d, sum(cds) cds, sum(nboth) nb, sum(eq) eq, sum(only_b) ob, sum(mins) mins, sum(mins_diff) md, max(maxdiff) mx, count(*) filter (nexp <> nexp_e) nexp_ne, sum(exp_bad) xb, sum(band_exp) be, sum(band_miss) bm, sum(band_out) bo from bday_b1 group by all order by 1, 2, 3", 60)
    show(con, '1 秒与 1 分钟不同的日子', "select date, count(*) syms, sum(nboth - eq) ne, sum(only_b) ob, sum(mins_diff) md, max(maxdiff) mx, string_agg(sym, ',')[1:80] from bday_b1 where nboth > eq or only_b > 0 group by 1 order by sum(nboth - eq) + sum(only_b) desc", 60)
    show(con, '现价带里缺行权价最多的标的·年', "select sym, date // 10000 y, count(*) d, sum(band_exp) be, sum(band_miss) bm, sum(band_miss) / sum(band_exp) r, count(*) filter (band_miss > 0) md, sum(band_out) bo, sum(cds) cds from bday_b1 group by all having sum(band_miss) > 0.02 * sum(band_exp) or sum(band_out) > 0.02 * sum(cds) order by r desc", 80)
    show(con, '到期个数与应有不同', "select sym, date // 10000 y, count(*) d, min(date), max(date), any_value(nexp), any_value(nexp_e) from bday_b1 where nexp <> nexp_e or exp_bad > 0 group by all order by 3 desc", 60)
if sec('g1'):
    show(con, 'Greeks 一阶', "select sym, date // 10000 y, count(*) d, sum(cds) cds, sum(nboth) nb, sum(qdiff) qd, sum(only_g) og, sum(only_q) oq, sum(und_multi) um, sum(und_zero) uz, median(abs(und_close / und_eod - 1)) dc, max(abs(und_close / und_eod - 1)) mc, max(und_frun) fr, max(ums_max_lag) lag from bday_g1 group by all order by 1, 2", 40)
    show(con, '一阶与 1 分钟报价不同的日子', "select date, string_agg(sym, ','), sum(qdiff) qd, sum(only_g) og, sum(only_q) oq, sum(nboth) nb from bday_g1 where qdiff + only_g + only_q > 0 group by 1 order by sum(qdiff) + sum(only_g) + sum(only_q) desc", 60)
    show(con, '标的价静止 ≥ 5 分钟', f"select sym, date, und_frun, und_frun_start / 3600000.0 from bday_g1 where und_frun >= 5 and not (date in {HALF} and und_frun_start >= 46000000) order by 3 desc", 60)
    show(con, '标的价盘中与收盘差 > 1%', "select sym, date, und_close, und_eod, und_min, und_max from bday_g1 where abs(und_close / und_eod - 1) > 0.005 or und_max > 1.2 * und_min order by date", 60)
if sec('cov'):
    con.execute("create table td as select date from bday_q where kind = 'quote_1m' and src = 'extra' group by date having count(distinct sym) > 25")
    show(con, '交易日', "select date // 10000 y, count(*) from td group by 1 order by 1")
    show(con, '各数据集缺的标的·交易日（首末日之间，按最宽规格）', """with b as (select distinct kind, sym, date from bday_q where src = 'extra'), s as (select kind, sym, min(date) a, max(date) b from b group by all), m as (select s.kind, s.sym, td.date from s join td on td.date between s.a and s.b left join b on b.kind = s.kind and b.sym = s.sym and b.date = td.date where b.sym is null)
        select kind, date // 10000 y, count(*) n, count(distinct sym) syms, count(distinct date) d from m group by all order by 1, 2""", 60)
    show(con, '缺的日子', """with b as (select distinct kind, sym, date from bday_q where src = 'extra'), s as (select kind, sym, min(date) a, max(date) b from b group by all), m as (select s.kind, s.sym, td.date from s join td on td.date between s.a and s.b left join b on b.kind = s.kind and b.sym = s.sym and b.date = td.date where b.sym is null)
        select kind, date, count(*) n, string_agg(sym, ',' order by sym)[1:160] from m group by all order by 1, 3 desc, 2""", 160)
    show(con, '不是交易日却有数据', "select kind, date, count(distinct sym) syms, sum(cds) cds, string_agg(distinct sym, ',')[1:80] from bday_q where src = 'extra' and date not in (select date from td) group by all order by 1, 2", 80)
    show(con, '合约数骤减（不到前后几天一半）', """with a as (select kind, spec, sym, date, cds, median(cds) over w p, median(cds) over v q from bday_q where src = 'extra' and kind <> 'tq' window w as (partition by kind, spec, sym order by date rows between 5 preceding and 1 preceding), v as (partition by kind, spec, sym order by date rows between 1 following and 5 following))
        select kind, date, count(distinct sym) syms, string_agg(sym || ':' || cds || '/' || p::int, ',' order by p desc)[1:160] from a where p >= 60 and q >= 60 and cds < 0.5 * least(p, q) group by all order by 3 desc, 1, 2""", 80)
