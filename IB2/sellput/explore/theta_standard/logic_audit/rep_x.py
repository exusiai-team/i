"""持仓增量与成交量：分别用 EOD 成交量和逐笔成交量验证，看缺的是 EOD 还是逐笔也缺。只读，只打印计数。用法 rep_x.py SYM.YYYYMM,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from rep_s_util import pick

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, ym = it.split('.')
    ym = int(ym)
    oi, e, t = pick('option_oi', s, ym), pick('option_eod', s, ym), pick('option_trade_quote', s, ym)
    if not (oi and e and t):
        print('没有文件', it, bool(oi), bool(e), bool(t))
        continue
    g = {k: v[0] for k, v in C.fetch([oi, e, t], Path('dl')).items()}
    w = f'where date // 100 = {ym}'
    con.execute(f"create or replace temp table o as select date, expiration::int exp, strike, \"right\" cp, max(open_interest) oi from read_parquet('{g[oi]}', hive_partitioning = false) {w} group by all")
    con.execute(f"create or replace temp table e as select date, expiration::int exp, strike, \"right\" cp, max(volume) v from read_parquet('{g[e]}', hive_partitioning = false) {w} group by all")
    con.execute(f"create or replace temp table t as select date, expiration::int exp, strike, \"right\" cp, sum(size) v, min(ms_of_day) f, max(ms_of_day) l from read_parquet('{g[t]}', hive_partitioning = false) {w} group by all")
    con.execute('create or replace temp table dd as select date, row_number() over (order by date)::int i from (select distinct date from e)')
    con.execute("""create or replace temp table j as select x.date d, o.exp, o.strike, o.cp, o.oi - p.oi inc, coalesce(e.v, 0) ev, coalesce(t.v, 0) tv, e.v is null noe from o join dd using (date) join dd x on x.i = dd.i - 1 join o p on p.date = x.date and p.exp = o.exp and p.strike = o.strike and p.cp = o.cp
        left join e on e.date = x.date and e.exp = o.exp and e.strike = o.strike and e.cp = o.cp left join t on t.date = x.date and t.exp = o.exp and t.strike = o.strike and t.cp = o.cp""")
    r = con.execute("select count(*) filter (inc > 0), count(*) filter (inc > 0 and inc > ev), count(*) filter (inc > 0 and inc > tv), count(*) filter (inc > ev and inc > 0 and ev = 0), count(*) filter (inc > tv and inc > 0 and tv = 0), sum(ev), sum(tv), count(*) filter (ev = 0 and tv > 0), sum(tv) filter (ev = 0), count(*) filter (ev > 0 and tv > ev), count(*) filter (ev > tv), count(*) filter (inc > ev and inc > 0 and noe) from j").fetchone()
    print(f'X {it} 增量合约·日 {r[0]}；超过 EOD 量 {r[1]}（{r[1] / r[0]:.3f}，其中 EOD 量为 0 的 {r[3]}，没有 EOD 行的 {r[11]}）；超过逐笔量 {r[2]}（{r[2] / r[0]:.3f}，其中逐笔为 0 的 {r[4]}）；总量 EOD {r[5]} 逐笔 {r[6]}；EOD 为 0 而逐笔有 {r[7]} 个合约·日 {r[8]} 张；逐笔多于 EOD {r[9]}；EOD 多于逐笔 {r[10]}', flush=True)
    for k in con.execute("select case when tv >= ev and inc <= tv then '逐笔能解释' when tv = 0 then '逐笔为0' else '逐笔也不够' end k, count(*), min(inc - ev), median(inc - ev), max(inc - ev) from j where inc > 0 and inc > ev group by 1").fetchall():
        print('   ', *k)
    for v in g.values():
        Path(v).unlink(missing_ok=True)
