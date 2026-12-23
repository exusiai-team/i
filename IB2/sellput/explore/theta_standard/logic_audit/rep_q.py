"""EOD 成交量是不是缺了一段时间的成交：核心标的逐笔对 EOD，按截止时刻找最吻合的窗口。只读，只打印计数。用法 rep_q.py SYM.YYYYMMDD,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from sqlx import lst

con = sqlx.connect()


def f(ds, sym, ym, pick):
    ps = []
    for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and pick in p:
            ps.append(dict(q, path=p))
    return [max(ps, key=C.rank)['path']] if ps else []


for it in sys.argv[1].split(','):
    s, d = it.split('.')
    d = int(d)
    e, t = f('option_eod', s, d // 100, 'dte3650') or f('option_eod', s, d // 100, 'dte120'), f('option_trade_quote', s, d // 100, 'tq_')
    if not e or not t:
        print('没有文件', it, bool(e), bool(t))
        continue
    g = C.fetch(e + t, Path('dl'))
    con.execute(f"create or replace temp table e as select expiration::int exp, strike, \"right\" cp, volume v, \"count\" c, last_trade_ms_of_day lt from read_parquet('{g[e[0]][0]}', hive_partitioning = false) where date = {d}")
    con.execute(f"create or replace temp table t as select expiration::int exp, strike, \"right\" cp, ms_of_day ms, size from read_parquet('{g[t[0]][0]}', hive_partitioning = false) where date = {d}")
    ev, ec, lt = con.execute('select sum(v), sum(c), max(lt) / 3600000.0 from e').fetchone()
    tv, tc = con.execute('select sum(size), count(*) from t').fetchone()
    con.execute('create or replace temp table j as select coalesce(e.exp, x.exp) exp, coalesce(e.strike, x.strike) k, coalesce(e.cp, x.cp) cp, coalesce(v, 0) v, coalesce(tv, 0) tv from e full join (select exp, strike, cp, sum(size) tv from t group by all) x on e.exp = x.exp and e.strike = x.strike and e.cp = x.cp where coalesce(v, 0) > 0 or coalesce(tv, 0) > 0')
    n, eq, lss, only = con.execute('select count(*), count(*) filter (v = tv), count(*) filter (v < tv), count(*) filter (v = 0) from j').fetchone()
    # 差额最多集中在哪个小时：对 v < tv 的合约，看它们各小时的成交
    hrs = con.execute("select ms // 1800000 / 2.0 h, sum(size) s, sum(size) filter (d) sd from (select t.*, j.v < j.tv d from t join j on t.exp = j.exp and t.strike = j.k and t.cp = j.cp) group by 1 order by 1").fetchall()
    # EOD 最后成交时刻早于逐笔最后成交时刻的合约，EOD 时刻的分布
    q = con.execute("select median(e.lt) / 3600000.0, count(*), count(*) filter (e.lt < x.m - 60000) from e join (select exp, strike, cp, max(ms) m from t group by all) x using (exp, strike, cp) where e.v > 0").fetchone()
    # 缺的那段：从 a 点到 b 点的成交全没算时，与 EOD 完全一致的合约最多的 (a, b)
    con.execute("create or replace temp table h as select exp, strike k, cp, ms // 900000 b, sum(size) s from t group by all")
    best = con.execute("""with w as (select a.r a, b.r b from range(38, 66) a(r), range(38, 67) b(r) where b.r > a.r), x as (select w.a, w.b, h.exp, h.k, h.cp, sum(h.s) filter (h.b < w.a or h.b >= w.b) s from h, w group by all)
        select a / 4.0, b / 4.0, count(*) filter (coalesce(x.s, 0) = j.v) k from x join j using (exp, k, cp) where j.v < j.tv group by 1, 2 order by 3 desc limit 3""").fetchall()
    print(it, f'EOD 量 {ev} 笔数 {ec}；逐笔 {tv} {tc}；比 {ev / tv:.3f}；合约 {n} 相同 {eq} 少于逐笔 {lss} 其中 EOD 为 0 {only}；EOD 最后成交早于逐笔 {q[2]}/{q[1]}，中位 {q[0]:.2f}；最吻合的缺口（时, 时, 合约数）{[(float(a), float(b), k) for a, b, k in best]}', flush=True)
    for v in g.values():
        Path(v[0]).unlink(missing_ok=True)
