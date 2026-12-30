"""12 月短块按天复查：把 <起始段> 以后的短块（连同前一段作对照）用全量核查同一套检查（scan_a / scan_b）重跑一遍，再按天汇总。只读，只打印计数、日期与标的。

用法：rep_da.py <要查的第一天 MMDD> <对照段起始 MMDD>，例如 rep_da.py 1223 1218
"""
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import common as C
import plan as P
import sqlx
from report_util import db, show
from sqlx import lst

d0, base = sys.argv[1], sys.argv[2]
D0 = int('2026' + d0)
rows = C.listing('partial/2026-12/')
seg = defaultdict(dict)          # (规格, 标的) → {段: 有没有数据}
for p, s, h, u in rows:
    m = re.match(r'partial/2026-12/([^/]+)/(\d{4}-\d{4})/[^/]+/underlying=([^/]+)/', p)
    if m:
        k = seg[(m[1], m[3])]
        k[m[2]] = k.get(m[2], False) or p.endswith('.parquet')
segs = sorted({x for v in seg.values() for x in v if x[-4:] >= d0})
print('这次查的段', segs)
for g in segs:
    miss, none = defaultdict(list), defaultdict(list)
    for (spec, sym), v in seg.items():
        if spec.startswith('pool2'):
            continue
        if g not in v:
            none[spec].append(sym)
        elif not v[g] and any(v[x] for x in v if x < g):
            miss[spec].append(sym)
    print(g, '以前有数据、这一段是「无数据」标记的', {k: (len(x), x[:12]) for k, x in miss.items()}, '；这一段连标记都没有的', {k: (len(x), x[:12]) for k, x in none.items()})
use = [r for r in rows if (m := re.match(r'partial/2026-12/([^/]+)/(\d{4})-(\d{4})/', r[0])) and m[3] >= base and not m[1].startswith('pool2')]
print('要打开的 parquet', sum(r[0].endswith('.parquet') for r in use), '个', sum(r[1] for r in use) / 1e9, 'GB')
ps, other, a, b = P.build(use)
print('不认识的文件', len(other), other[:5])
ua = [dict(stage='a', key=['a', s], files=[{k: p.get(k) for k in P.SLIM} for p in xs]) for s, xs in a.items()]
ub = [dict(stage='b', key=['b', s, y], files=[{k: p.get(k) for k in P.SLIM} for p in xs]) for (s, y), xs in b.items()]
pr = []
for tag, us, n in (('a', ua, 1), ('b', ub, 2)):
    sh, load = P.shard(us, n, lambda u: sum(p['size'] for p in u['files']) + 1e5)
    for i, s in enumerate(sh):
        w = Path(f'w_{tag}{i}').resolve()
        w.mkdir(exist_ok=True)
        with open(w / 'listing.tsv', 'w') as f:
            f.write('path\tsize\thash\tuploaded\n' + ''.join('\t'.join(map(str, r)) + '\n' for r in use))
        json.dump(s, open(w / f'units_{tag}_{i}.json', 'w'))
        pr.append((w, subprocess.Popen([sys.executable, '-B', str(C.HERE / 'scan.py'), '--units', str(w / f'units_{tag}_{i}.json'), '--budget-min', '45'], cwd=w, env={**os.environ, 'SQLMEM': '5GB'}, stdout=open(w / 'log', 'w'), stderr=subprocess.STDOUT)))
for w, q in pr:
    q.wait()
    t = (w / 'log').read_text()
    print(w.name, '退出', q.returncode, t.strip().splitlines()[-1][:200])
    for ln in t.splitlines():
        if '出错' in ln or '时间用完' in ln:
            print('  ', ln[:300])
con = db('.')
con.execute("set memory_limit='12GB'")
for x in sqlx.MACROS.split('create or replace macro'):
    if x.strip() and not x.strip().startswith(('ncdf', 'tail')):
        con.execute('create or replace temp macro ' + x.strip().rstrip(';'))
DAYS = '(select distinct date from bday_eod)'
show(con, '打不开的文件', 'select * from files where err is not null')
show(con, '每个文件真有哪几天', "select kind, src, regexp_extract(path, '2026-12/([^/]+)/', 1) spec, regexp_extract(path, '/(\\d{4}-\\d{4})/', 1) seg, dmin, dmax, ndays, count(*) files, sum(rows)::bigint nrows from files group by all order by 1, 3, 4, 5", 200)
show(con, 'EOD 每天', "select date, count(distinct sym) syms, sum(n)::bigint n, sum(nvol)::bigint nvol, sum(vol)::bigint vol, sum(cnt)::bigint cnt, sum(noquote)::bigint noq, sum(dup)::bigint dup, min(cr_min) / 3600000.0 cr0, max(cr_max) / 3600000.0 cr1, max(lt_max) / 3600000.0 lt1 from bday_eod group by 1 order by 1")
show(con, 'EOD 过半没有收盘报价', "select date, count(*) syms, string_agg(sym || ':' || noquote || '/' || n, ' ' order by n desc)[1:300] eg from bday_eod where n >= 20 and noquote > 0.5 * n group by 1 order by 1")
show(con, '持仓量每天', "select date, count(distinct sym) syms, sum(n)::bigint n, sum(oi)::bigint oi, sum(dup)::bigint dup, sum(oi0)::bigint oi0, min(ms_min) / 3600000.0 a, max(ms_max) / 3600000.0 b from bday_oi group by 1 order by 1")
show(con, '持仓增量与成交量', "select date, sum(n)::bigint n, sum(nsame)::bigint same, sum(ninc)::bigint inc, sum(bad_same)::bigint bad_same, sum(bad_next)::bigint bad_next, sum(bad_prev)::bigint bad_prev from bday_doi group by 1 order by 1")
show(con, '持仓量整只和前一天一模一样（50 个合约以上）', f"select date, count(*) syms, string_agg(sym || ':' || n, ' ' order by n desc)[1:300] from bday_doi where n >= 50 and nsame = n and nvol > 0 group by 1 order by 1")
show(con, 'Greeks EOD 每天', "select date, count(distinct sym) syms, sum(n)::bigint n, sum(iv0)::bigint iv0, sum(delta0)::bigint d0, sum(noquote)::bigint noq, sum(dup)::bigint dup, count(*) filter (und_n > 1) undmulti, count(*) filter (und_min <= 0) und0, median(r_med) r, median(tgap_med) tgap, max(ums_max) / 3600000.0 ums from bday_gk group by 1 order by 1")
show(con, '三种日线互相对照', "select date, count(*) syms, sum(both_eg)::bigint eg, sum(only_e_g)::bigint only_e_g, sum(only_g)::bigint only_g, sum(both_eo)::bigint eo, sum(only_e_o)::bigint only_e_o, sum(only_e_o_new)::bigint new, sum(only_e_o_vol)::bigint had_vol, sum(only_o)::bigint only_o, sum(hole1)::bigint hole1, sum(holem)::bigint holem, sum(nv2)::bigint nv2, sum(ncopy)::bigint ncopy, sum(nq2)::bigint nq2, sum(nqcopy)::bigint nqcopy from bday_x group by 1 order by 1")
show(con, '日线违反项：每天几只、几行', "select kind, chk, " + ', '.join(f"count(distinct sym) filter (date = {d}) s{d % 10000}, coalesce(sum(n) filter (date = {d}), 0)::bigint n{d % 10000}" for d in (20261218, 20261221, 20261222, *[r[0] for r in con.execute(f'select date from {DAYS} where date >= {D0} order by 1').fetchall()])) + " from vday group by all order by 1, 2", 200)
show(con, '日线违反项：比对照段明显多的标的', f"""with b as (select kind, spec, chk, sym, max(n) n from vday where date < {D0} group by all), x as (select v.*, coalesce(b.n, 0) bn from vday v left join b using (kind, spec, chk, sym) where v.date >= {D0} and v.n >= 5 and v.n > 3 * coalesce(b.n, 0))
    select kind, chk, date, count(*) syms, sum(n)::bigint n, max(mag) mag, string_agg(sym || ':' || n || '(' || bn || ')', ' ' order by n desc)[1:260] eg from x group by all order by 1, 2, 3""", 200)
show(con, '同一只前后两天合约数差很多', f"with a as (select sym, date, sum(n) n, lag(sum(n)) over (partition by sym order by date) p from bday_eod group by 1, 2) select date, count(*) syms, string_agg(sym || ':' || p || '→' || n, ' ' order by abs(n - p) desc)[1:400] from a where p >= 20 and (n < 0.8 * p or n > 1.3 * p) and date >= {D0} group by 1 order by 1")
show(con, '收盘推出来的标的价与 Greeks 里的标的价差 1% 以上', f"select date, count(*) syms, string_agg(sym || ':' || round(s_par, 2) || '/' || round(und, 2), ' ' order by abs(s_par / und - 1) desc)[1:400] from bday_x where par_n >= 5 and par_hs < 0.01 * und and abs(s_par / und - 1) > 0.01 and date >= {D0 - 5} group by 1 order by 1")
show(con, '标的价一天变 15% 以上', f"with a as (select sym, date, und, lag(und) over (partition by sym order by date) p from bday_x where und > 0) select date, sym, round(p, 2) p, round(und, 2) u from a where abs(und / p - 1) > 0.15 and date >= {D0} order by 1, 2", 80)
show(con, '标的价和前一天完全相同', f"with a as (select sym, date, und, lag(und) over (partition by sym order by date) p from bday_x where und > 0) select date, count(*) n, count(*) filter (und = p) same, string_agg(sym, ' ') filter (und = p) eg from a where date >= {D0 - 5} group by 1 order by 1")
show(con, '盘中每天', "select kind, spec, date, count(distinct sym) syms, sum(cds)::bigint cds, sum(nrows)::bigint nrows, string_agg(distinct nmode::varchar, ',') modes, sum(noff)::bigint noff, min(m0) / 3600000.0 a, max(m1) / 3600000.0 b, sum(novalid)::bigint novalid, sum(allzero)::bigint allzero, max(frun) frun, arg_max(sym, frun) frsym, arg_max(frun_start, frun) / 3600000.0 frst from bday_q group by all order by 1, 2, 3", 200)
show(con, '盘中最长静止段超过 5 格（不含 1 秒）', f"select kind, date, count(*) syms, string_agg(sym || ':' || frun || '@' || round(frun_start / 3600000.0, 2), ' ' order by frun desc)[1:300] from bday_q where kind = 'quote_1m' and frun > 5 group by all order by 1, 2")
show(con, '1 分钟与 EOD', "select date, count(*) syms, sum(nboth)::bigint n, sum(only_e)::bigint only_e, sum(only_e_vol)::bigint had_vol, sum(only_q)::bigint only_q, sum(eq16)::bigint eq16, sum(eq1615)::bigint eq1615, sum(far16)::bigint far16, sum(far1615)::bigint far1615, sum(e0_q)::bigint e0_q, sum(e_q0)::bigint e_q0 from bday_qe group by 1 order by 1")
show(con, '1 分钟有缺合约的标的', f"select date, count(*) syms, string_agg(sym || ':' || only_e || '/' || only_q || '/' || nboth, ' ' order by only_e + only_q desc)[1:400] from bday_qe where only_e + only_q > 0 and date >= {D0 - 5} group by 1 order by 1")
show(con, '逐笔与 EOD', "select date, count(*) syms, sum(nboth)::bigint n, sum(only_e)::bigint only_e, sum(only_e_vol)::bigint only_e_vol, sum(only_t)::bigint only_t, sum(only_t_vol)::bigint only_t_vol, sum(vol_eq)::bigint veq, sum(t_gt)::bigint gt, sum(t_lt)::bigint lt, sum(cnt_eq)::bigint ceq, sum(hi_out)::bigint hi, sum(lo_out)::bigint lo, sum(last_eq)::bigint last, sum(first_eq)::bigint first, sum(tvol)::bigint tvol, sum(evol)::bigint evol, sum(tcnt)::bigint tcnt, sum(ecnt)::bigint ecnt from bday_te group by 1 order by 1")
show(con, '逐笔成交量比 EOD 少或多 1% 以上的标的', f"select date, count(*) syms, string_agg(sym || ':' || tvol || '/' || evol, ' ' order by abs(tvol - evol) desc)[1:400] from bday_te where abs(tvol - evol) > 0.01 * greatest(evol, 100) and date >= {D0 - 5} group by 1 order by 1")
show(con, '1 秒与 1 分钟', "select spec, date, count(*) syms, sum(cds)::bigint cds, sum(nboth)::bigint nboth, sum(eq)::bigint eq, sum(only_b)::bigint only_b, sum(mins)::bigint mins, sum(mins_diff)::bigint diff, max(maxdiff) mx, sum(nexp)::bigint nexp, sum(nexp_e)::bigint nexp_e, sum(exp_bad)::bigint xb, sum(band_exp)::bigint be, sum(band_miss)::bigint bm, sum(band_out)::bigint bo from bday_b1 group by all order by 1, 2", 60)
show(con, '1 秒带里缺合约的标的', f"select date, string_agg(sym || ':' || band_miss || '/' || band_exp || ' 到期日 ' || nexp || '/' || nexp_e, ' ' order by band_miss desc)[1:400] from bday_b1 where (band_miss > 0 or nexp <> nexp_e or exp_bad > 0) and date >= {D0 - 5} group by 1 order by 1")
ds = [20261218, 20261221, 20261222, *[r[0] for r in con.execute(f'select date from {DAYS} where date >= {D0} order by 1').fetchall()]]
show(con, '盘中违反项：每天几只、几个合约·日', "select kind, chk, " + ', '.join(f"count(distinct sym) filter (date = {d}) s{d % 10000}, coalesce(sum(cds) filter (date = {d}), 0)::bigint c{d % 10000}" for d in ds) + " from vq group by all order by 1, 2", 200)
show(con, '盘中违反项：比对照段明显多的标的', f"""with b as (select kind, spec, chk, sym, max(cds) n from vq where date < {D0} group by all), x as (select v.*, coalesce(b.n, 0) bn from vq v left join b using (kind, spec, chk, sym) where v.date >= {D0} and v.cds >= 5 and v.cds > 3 * coalesce(b.n, 0))
    select kind, chk, date, count(*) syms, sum(cds)::bigint n, max(mag) mag, string_agg(sym || ':' || cds || '(' || bn || ')', ' ' order by cds desc)[1:260] eg from x group by all order by 1, 2, 3""", 200)
# 同一时刻很多标的一起没报价 / 倒挂：整段断线的样子
con.execute('create table mm (sym varchar, date int, ms int, n int, z int, cr int)')
xs = [p for p in ps if p['kind'] == 'quote_1m' and p['ext'] == 'parquet' and re.search(r'/(\d{4})-(\d{4})/', p['path'])[2] >= d0]
for i in range(0, len(xs), 30):
    g = C.fetch([p['path'] for p in xs[i:i + 30]], Path('dl2'))
    con.execute(f"""insert into mm with q as (select regexp_extract(filename, 'underlying=([^/]+)/', 1) sym, date::int date, expiration, strike, "right" cp, ms_of_day ms, bid, ask from read_parquet({lst([v[0] for v in g.values()])}, filename = true, union_by_name = true, hive_partitioning = false)),
        ok as (select sym, date, expiration, strike, cp, min(ms) filter (ask > 0) v from q group by all having v is not null)
        select sym, date, ms, count(*), count(*) filter (ask <= 0), count(*) filter (bid > ask and ask > 0) from q join ok using (sym, date, expiration, strike, cp) where ms > v group by 1, 2, 3""")
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
show(con, '同一分钟里，超过一成合约没报价或倒挂的标的数（09:31 以后）', f"select date, ms / 3600000.0 h, count(*) filter (z > 0.1 * n) zs, count(*) filter (cr > 0.1 * n) crs, sum(z)::bigint z, sum(cr)::bigint cr, string_agg(sym, ' ') filter (z > 0.1 * n or cr > 0.1 * n) eg from mm where ms > 34200000 and date >= {D0} group by 1, 2 having zs + crs >= 2 order by zs + crs desc, 1, 2", 60)
