"""日线级全量结果的逐类归因：每类矛盾落在哪些标的、年份、日子。只打印计数与位置。"""
import sys

from report_util import db, show

con = db()
part = set(sys.argv[1].split(',')) if len(sys.argv) > 1 else None


def sec(k):
    return part is None or k in part


core = "('RUT','RUTW','SPX','SPXW','VIX','NDX','NDXP','XND')"
con.execute("""create table td as select date from bday_eod where src in ('extra', 'partial') group by date having count(distinct sym) > 200""")
con.execute("create table td2 as select date, row_number() over (order by date)::int i from td")
con.execute("""create view ue as select sym, date, max(n) n, max(vol) vol, max(nvol) nvol, max(noquote) noquote from bday_eod where src in ('extra', 'partial') group by 1, 2""")
con.execute("""create view uo as select sym, date, max(n) n, max(oi) oi from bday_oi where src in ('extra', 'partial') group by 1, 2""")
con.execute("""create view ug as select sym, date, max(n) n, max(und_n) und_n, any_value(und_max) und from bday_gk where src in ('extra', 'partial') group by 1, 2""")
if sec('base'):
    show(con, '单元', "select count(*) n, sum(files) files, sum(bytes) / 1e9 gb, sum(sec) / 3600 h, count(err) errs from unit")
    show(con, '单元出错', 'select key, err from unit where err is not null', 60)
    show(con, '文件', "select src, kind, spec, count(*) files, sum(rows) nrows, count(cover) covered, count(err) errs, count(distinct sig) sigs, count(*) filter (rows = 0) empty, count(distinct sym) syms, min(dmin), max(dmax) from files group by all order by 2, 1, 3")
    show(con, '交易日总数', "select date // 10000 y, count(*) from td group by 1 order by 1")
    show(con, 'vday 总量', "select kind, chk, src, sum(n) n, count(distinct sym) syms, count(distinct (sym, date)) sdays, max(mag) mag, min(date), max(date) from vday group by all order by 1, 4 desc", 200)
if sec('years'):
    show(con, 'vday 按年', "select kind, chk, date // 10000 y, sum(n) n, count(distinct sym) syms, count(distinct (sym, date)) sdays from vday where src = 'extra' and chk not in ('exp_lt_date7', 'dte_gt') group by all order by 1, 2, 3", 500)
if sec('top'):
    show(con, '每项最集中的标的', "select * from (select kind, chk, sym, sum(n) n, count(distinct date) d, min(date), max(date), max(mag) mag from vday where src = 'extra' group by all) qualify row_number() over (partition by kind, chk order by n desc) <= 5 order by kind, chk, n desc", 400)
if sec('topday'):
    show(con, '每项最集中的日子', "select * from (select kind, chk, date, sum(n) n, count(distinct sym) syms from vday where src = 'extra' group by all) qualify row_number() over (partition by kind, chk order by n desc) <= 5 order by kind, chk, n desc", 400)
if sec('base2'):
    show(con, 'EOD 每年', "select spec, date // 10000 y, count(*) nd, sum(n) n, sum(nvol) nvol, sum(noquote) noquote, sum(bid0) bid0, sum(locked) locked, sum(dup) dup, min(cr_min), max(cr_max), max(lt_max) from bday_eod where src = 'extra' group by all order by 1, 2", 40)
    show(con, 'OI 每年', "select spec, date // 10000 y, count(*) nd, sum(n) n, sum(oi0) oi0, min(ms_min), max(ms_max), median(ms_min) med, sum(dup) dup, count(*) filter (dup > 0) dupd from bday_oi where src = 'extra' group by all order by 1, 2", 40)
    show(con, 'Greeks 每年', "select spec, date // 10000 y, count(*) nd, sum(n) n, sum(iv0) iv0, sum(delta0) delta0, sum(noquote) noquote, count(*) filter (und_n > 1) und_multi, median(r_med) r, quantile_cont(r_med, 0.01) r1, quantile_cont(r_med, 0.99) r99, median(tgap_med) tgap, min(ums_min), max(ums_max), sum(iverr) iverr, sum(dup) dup from bday_gk where src = 'extra' group by all order by 1, 2", 40)
    show(con, '标的价多个值的日子', "select sym, date, und_n, und_min, und_max from bday_gk where und_n > 1 order by und_max / und_min desc", 60)
if sec('cov'):
    con.execute("""create table sp as select sym, min(date) a, max(date) b from (select sym, date from ue union all select sym, date from uo union all select sym, date from ug) group by 1""")
    for nm, v in (('EOD', 'ue'), ('OI', 'uo'), ('Greeks', 'ug')):
        show(con, f'{nm}：别的数据集有、它没有的标的·交易日', f"""with u as (select sym, date from ue union select sym, date from uo union select sym, date from ug), m as (select u.sym, u.date from u join td using (date) left join {v} x using (sym, date) where x.sym is null)
            select date // 10000 y, count(*) n, count(distinct sym) syms, count(distinct date) d from m group by 1 order by 1""", 20)
    show(con, '三类都没有、前后都有数据的标的·交易日（整天消失）', """with u as (select sym, date from ue union select sym, date from uo union select sym, date from ug), s as (select sym, min(date) a, max(date) b from u group by 1), m as (select s.sym, td.date from s join td on td.date between s.a and s.b left join u on u.sym = s.sym and u.date = td.date where u.sym is null)
        select date // 10000 y, count(*) n, count(distinct sym) syms, count(distinct date) d from m group by 1 order by 1""", 20)
    show(con, '整天消失最多的日子', """with u as (select sym, date from ue union select sym, date from uo union select sym, date from ug), s as (select sym, min(date) a, max(date) b from u group by 1), m as (select s.sym, td.date from s join td on td.date between s.a and s.b left join u on u.sym = s.sym and u.date = td.date where u.sym is null)
        select date, count(*) n, string_agg(sym, ',' order by sym)[1:200] from m group by 1 order by 2 desc""", 40)
    show(con, '整天消失最多的标的', """with u as (select sym, date from ue union select sym, date from uo union select sym, date from ug), s as (select sym, min(date) a, max(date) b from u group by 1), m as (select s.sym, td.date from s join td on td.date between s.a and s.b left join u on u.sym = s.sym and u.date = td.date where u.sym is null)
        select sym, count(*) n, min(date), max(date) from m group by 1 order by 2 desc""", 80)
    show(con, '不是交易日却有数据', """select ds, date, count(distinct sym) syms, sum(n) n, string_agg(sym, ',' order by n desc)[1:80] eg from (select 'eod' ds, sym, date, n from ue union all select 'oi', sym, date, n from uo union all select 'gk', sym, date, n from ug) where date not in (select date from td) group by all order by 1, 2""", 200)
if sec('jump'):
    for nm, v in (('EOD', 'ue'), ('OI', 'uo'), ('Greeks', 'ug')):
        show(con, f'{nm} 合约数只有前后几天一半以下的日子（标的平时 ≥ 100 个合约）', f"""with a as (select sym, date, n, median(n) over (partition by sym order by date rows between 5 preceding and 1 preceding) p, median(n) over (partition by sym order by date rows between 1 following and 5 following) q from {v})
            select date, count(*) syms, string_agg(sym || ':' || n || '/' || p::int, ',' order by p desc)[1:220] eg from a where p >= 100 and q >= 100 and n < 0.5 * least(p, q) group by 1 order by 2 desc, 1""", 80)
if sec('copy'):
    show(con, '与前一日成交、收盘、报价完全相同的合约占比过半的日子', "select date, count(*) syms, sum(ncopy) c, sum(nv2) n, string_agg(sym, ',' order by nv2 desc)[1:120] from bday_x where nv2 >= 5 and ncopy > 0.5 * nv2 group by 1 order by 2 desc", 60)
    show(con, '与前一日报价和挂单量完全相同的合约占比过半的日子', "select date, count(*) syms, sum(nqcopy) c, sum(nq2) n, string_agg(sym, ',' order by nq2 desc)[1:120] from bday_x where nq2 >= 20 and nqcopy > 0.5 * nq2 group by 1 order by 2 desc", 60)
if sec('und'):
    show(con, '平价推的标的价与 Greeks 标的价差 3% 以上（|差| 明显大于买卖价差，不含 VIX）', """select date // 10000 y, count(*) n, count(distinct sym) syms from bday_x where sym <> 'VIX' and und > 0 and abs(s_par - und) > 0.03 * und + 2 * par_hs group by 1 order by 1""", 20)
    show(con, '同上，最集中的标的', """select sym, count(*) n, min(date), max(date), median(s_par / und) r from bday_x where sym <> 'VIX' and und > 0 and abs(s_par - und) > 0.03 * und + 2 * par_hs group by 1 order by 2 desc""", 60)
    show(con, '同上，最集中的日子', """select date, count(*) n, string_agg(sym || ':' || round(s_par / und, 2), ',' order by sym)[1:200] from bday_x where sym <> 'VIX' and und > 0 and abs(s_par - und) > 0.03 * und + 2 * par_hs group by 1 order by 2 desc""", 40)
    show(con, '标的价更像前一天或后一天（平价价差对比）', """with a as (select sym, date, s_par, par_hs, und, lag(und) over w p, lead(und) over w q from bday_x where und > 0 and sym <> 'VIX' window w as (partition by sym order by date)),
        b as (select *, abs(s_par - und) d0, abs(s_par - p) d1, abs(s_par - q) d2 from a where s_par > 0) select date // 10000 y, count(*) n, count(*) filter (d0 > 0.01 * und + par_hs and d1 < 0.25 * d0) like_prev, count(*) filter (d0 > 0.01 * und + par_hs and d2 < 0.25 * d0) like_next from b group by 1 order by 1""", 20)
    show(con, '标的价像前一天的最集中日子', """with a as (select sym, date, s_par, par_hs, und, lag(und) over w p, lead(und) over w q from bday_x where und > 0 and sym <> 'VIX' window w as (partition by sym order by date)),
        b as (select *, abs(s_par - und) d0, abs(s_par - p) d1, abs(s_par - q) d2 from a where s_par > 0) select date, count(*) filter (d1 < 0.25 * d0) like_prev, count(*) filter (d2 < 0.25 * d0) like_next, string_agg(sym, ',')[1:120] from b where d0 > 0.01 * und + par_hs and least(d1, d2) < 0.25 * d0 group by 1 order by count(*) desc""", 40)
    show(con, '标的价单日跳变 ≥ 40%（拆合股、换公司）', """select sym, date, p, und, und / p r, d from (select sym, date, und, lag(und) over w p, i - lag(i) over w d from bday_x join td2 using (date) where und > 0 window w as (partition by sym order by date)) where und / p > 1.6 or und / p < 0.62 order by sym, date""", 400)
if sec('doi'):
    show(con, 'OI 三种日期假设', "select date // 10000 y, sum(ninc) inc, sum(bad_same) / sum(ninc) same_day, sum(bad_next) / sum(ninc) next_day, sum(bad_prev) / sum(ninc) prev_day, count(*) filter (nsame = n and nvol > 5 and n > 20) stale, count(distinct sym) filter (nsame = n and nvol > 5 and n > 20) stale_syms from bday_doi group by 1 order by 1")
    show(con, 'OI 和前一天完全一样（有成交）的日子', "select date, count(*) syms, sum(n) n, sum(nvol) nvol, string_agg(sym, ',' order by nvol desc)[1:160] from bday_doi where nsame = n and nvol > 5 and n > 20 group by 1 order by 2 desc", 80)
    show(con, 'OI 增量超过成交量的合约占比 > 20% 的日子', "select date, count(*) syms, sum(bad_same) bad, sum(ninc) inc, sum(bad_next) bn, sum(bad_prev) bp, string_agg(sym, ',' order by bad_same desc)[1:160] from bday_doi where ninc >= 10 and bad_same > 0.2 * ninc group by 1 order by 2 desc", 100)
    show(con, 'OI 发布时刻晚于 09:30 的日子', "select date // 100 ym, count(distinct date) d, count(distinct sym) syms, sum(n) n, max(mag) from vday where kind = 'oi' and chk = 'ms_late' group by 1 order by 1", 80)
if sec('eo'):
    show(con, 'EOD 与 OI 合约集合', "select date // 10000 y, sum(both_eo) b, sum(only_e_o) oe, sum(only_e_o_new) oe_new, sum(only_e_o_vol) oe_vol, sum(only_o) oo from bday_x group by 1 order by 1")
    show(con, 'OI 有整天、EOD 没有合约（非到期）最多的标的·日', "select sym, date, both_eo, only_o from bday_x where only_o > 0.3 * both_eo and only_o > 50 order by only_o desc", 40)
    show(con, 'EOD 有量、OI 没有且不是首日 最多的日子', "select date, sum(only_e_o_vol) n, count(*) filter (only_e_o_vol > 0) syms, sum(both_eo) b from bday_x group by 1 order by 2 desc", 40)
    show(con, 'EOD 与 Greeks 合约集合', "select date // 10000 y, sum(both_eg) b, sum(only_e_g) oe, sum(only_g) og, count(*) filter (only_e_g > 0.2 * (both_eg + only_e_g) and both_eg > 0) partial_days, count(*) filter (both_eg = 0 and only_e_g > 0) empty_days from bday_x group by 1 order by 1")
    show(con, 'Greeks 只覆盖一部分合约的日子', "select date, count(*) syms, sum(only_e_g) miss, sum(both_eg) b, string_agg(sym, ',' order by only_e_g desc)[1:120] from bday_x where only_e_g > 0.2 * (both_eg + only_e_g) and both_eg > 0 and only_e_g > 20 group by 1 order by 2 desc", 40)
    show(con, '合约中间缺一天', "select date, sum(hole1) h, count(*) filter (hole1 > 0) syms, sum(both_eo) b from bday_x group by 1 order by 2 desc", 40)
    show(con, '合约中间缺多天', "select date // 10000 y, sum(hole1) h1, sum(holem) hm, count(distinct sym) filter (holem > 0) syms from bday_x group by 1 order by 1")
if sec('spec'):
    show(con, '窄规格与宽规格不同', "select kind, narrow, wide, date // 10000 y, count(*) d, count(distinct sym) syms, sum(only_n) on_, sum(only_n_exp) on_exp, sum(only_w) ow, sum(diff) diff, sum(d_trade) dt, sum(d_quote) dq, sum(d_size) dz from xspec group by all order by 1, 2, 4", 60)
    show(con, '最集中的日子', "select kind, date, count(distinct sym) syms, sum(only_n) on_, sum(only_w) ow, sum(diff) diff, sum(d_trade) dt, sum(d_quote) dq, sum(d_size) dz, string_agg(distinct sym, ',')[1:80] from xspec group by all order by sum(xspec.diff) + sum(xspec.only_w) desc", 60)
    show(con, '最集中的标的', "select kind, sym, count(*) d, sum(only_n) on_, sum(only_n_exp) oe, sum(only_w) ow, sum(diff) diff, sum(d_trade) dt, sum(d_quote) dq, min(date), max(date) from xspec group by all order by sum(xspec.diff) + sum(xspec.only_w) + sum(xspec.only_n) desc", 60)
if sec('rm'):
    show(con, 'remapped', "select kind, count(*) d, count(distinct sym) syms, sum(n) n, count(*) filter (official_n > 0) overlap_days, sum(official_n) offn, sum(dup) dup, sum(in_prev) / sum(n) inp, sum(in_next) / sum(n) inn, count(*) filter (greatest(in_prev, in_next) < 0.5 * n) low_match from bday_rm group by 1")
    show(con, 'remapped 重合差或标的价跳', "select sym, kind, date, codes, n, official_n, in_prev, in_next, und, und_prev, und_next from bday_rm where official_n > 0 or greatest(in_prev, in_next) < 0.5 * n or (und > 0 and und_prev > 0 and abs(und / und_prev - 1) > 0.3 and abs(und / und_next - 1) > 0.3) order by sym, date", 100)
    show(con, 'closequote', "select sym, date // 100 ym, count(*) d, sum(n) n, sum(no_official) nooff, sum(official_quoted) offq, sum(crossed) cr, sum(ask0) a0, sum(still0) still0, sum(dup) dup from bday_cq group by all order by 1, 2", 60)
    show(con, 'closequote 检查', "select sym, chk, sum(n) n, count(distinct date) d, max(mag), min(date), max(date) from vday where kind = 'cq' group by all order by 1, 3 desc")
    show(con, '收盘报价整天大片为 0（不含已补的三只）', "select sym, count(*) d, sum(noquote) nq, sum(n) n, min(date), max(date) from ue where n >= 20 and noquote > 0.5 * n group by 1 order by 2 desc", 80)
    show(con, '收盘报价大片为 0 的日子', "select date, count(*) syms, sum(noquote) nq, string_agg(sym, ',' order by n desc)[1:140] from ue where n >= 20 and noquote > 0.5 * n group by 1 order by 2 desc", 60)
