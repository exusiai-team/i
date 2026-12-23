"""持仓量是不是部分合约没更新：逐日看持仓量发布时刻、前一日有成交的合约里持仓不变的占比、增量超过成交量的占比，并按到期日与发布时刻分组。只读，只打印计数。
用法 rep_s.py SYM.YYYYMMDD,…（日期是持仓量那一天）"""
import sys
from pathlib import Path

import common as C
import sqlx
from report_util import show
from sqlx import lst

con = sqlx.connect()


def f(ds, sym, yms):
    out = {}
    for y in {m // 100 for m in yms}:
        for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={y}/'):
            q = C.parse(p)
            if q and q['ext'] == 'parquet' and 'dte3650' not in p:
                for m in yms:
                    if q['a'] <= m <= q['b'] and (m not in out or C.rank(dict(q, path=p)) > C.rank(out[m])):
                        out[m] = dict(q, path=p)
    return [v['path'] for v in out.values()]


for it in sys.argv[1].split(','):
    s, d = it.split('.')
    d = int(d)
    m = d // 100
    pm = m - 1 if m % 100 > 1 else m - 89
    oi, e = f('option_oi', s, {pm, m}) or f('option_open_interest', s, {pm, m}), f('option_eod', s, {pm, m})
    if not oi or not e:
        print('没有文件', it, len(oi), len(e))
        continue
    g = {k: v[0] for k, v in C.fetch(list(dict.fromkeys(oi + e)), Path('dl')).items()}
    con.execute(f"create or replace temp table o0 as select distinct date, expiration::int exp, strike, \"right\" cp, open_interest oi, ms_of_day ms from read_parquet({lst([g[p] for p in dict.fromkeys(oi)])}, union_by_name = true, hive_partitioning = false)")
    con.execute(f"create or replace temp table e as select distinct date, expiration::int exp, strike, \"right\" cp, volume v from read_parquet({lst([g[p] for p in dict.fromkeys(e)])}, union_by_name = true, hive_partitioning = false)")
    con.execute('create or replace temp table dd as select date, row_number() over (order by date)::int i from (select distinct date from e)')
    con.execute('create or replace temp table o as select o0.*, i from o0 join dd using (date)')
    con.execute('create or replace temp table j as select o.date, o.exp, o.strike, o.cp, o.oi, o.ms, p.oi po, coalesce(e.v, 0) v, coalesce(b.v, 0) v2 from o join o p on p.i = o.i - 1 and p.exp = o.exp and p.strike = o.strike and p.cp = o.cp join dd x on x.i = o.i - 1 left join e on e.date = x.date and e.exp = o.exp and e.strike = o.strike and e.cp = o.cp join dd y on y.i = greatest(o.i - 2, 1) left join e b on b.date = y.date and b.exp = o.exp and b.strike = o.strike and b.cp = o.cp')
    i = con.execute(f'select i from dd where date = {d}').fetchone()[0]
    show(con, f'{it} 前后几天', f"select date, count(*) n, mode(ms) / 3600000.0 ms, count(distinct ms) nms, count(*) filter (v > 0) nv, count(*) filter (v > 0 and oi = po) / nullif(count(*) filter (v > 0), 0) same_v, count(*) filter (v >= 100 and oi = po) / nullif(count(*) filter (v >= 100), 0) same_big, count(*) filter (oi - po > v) / nullif(count(*) filter (oi > po), 0) gt, count(*) filter (abs(oi - po) > v) / nullif(count(*) filter (oi <> po), 0) agt, count(*) filter (abs(oi - po) > v2) / nullif(count(*) filter (oi <> po), 0) agt_prev from j join dd using (date) where i between {i - 3} and {i + 2} group by 1 order by 1", 10)
    show(con, f'{it} 前一日与当日按发布时刻', f"select date, ms // 1800000 / 2.0 h, count(*) n, count(*) filter (v >= 20 and oi = po) / nullif(count(*) filter (v >= 20), 0) same_big, count(*) filter (abs(oi - po) > v) / nullif(count(*) filter (oi <> po), 0) agt from j join dd using (date) where i between {i - 1} and {i} group by 1, 2 order by 1, 2", 12)
    for v in g.values():
        Path(v).unlink(missing_ok=True)
