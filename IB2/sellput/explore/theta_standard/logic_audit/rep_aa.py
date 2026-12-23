"""1 秒与 1 分钟报价在整分钟上不同：是哪一分钟、哪一边和前后对不上。只读，只打印计数与分钟。用法 rep_aa.py SYM.YYYYMMDD,…"""
import sys
from pathlib import Path

import common as C
import sqlx
from report_util import show

con = sqlx.connect()
for it in sys.argv[1].split(','):
    s, d = it.split('.')
    d = int(d)
    ym = d // 100
    qs = [dict(C.parse(p), path=p) for p, *_ in C.listing(f'extra/option_quote_1m/underlying={s}/year={ym // 100}/') if C.parse(p) and C.parse(p)['ext'] == 'parquet' and C.parse(p)['a'] <= ym <= C.parse(p)['b'] and 'dte45' in p]
    bs = [dict(C.parse(p), path=p) for p, *_ in C.listing(f'extra/option_quoteb_1s/underlying={s}/year={ym // 100}/') if C.parse(p) and C.parse(p)['ext'] == 'parquet' and C.parse(p)['a'] <= ym <= C.parse(p)['b']]
    print(it, '1 秒文件', [p['path'].rsplit('/', 1)[1] for p in bs], flush=True)
    q = max(qs, key=C.rank)['path']
    # 1 秒文件可能按月或按周分；都取
    g = {k: v[0] for k, v in C.fetch([q] + [p['path'] for p in bs], Path('dl')).items()}
    con.execute(f"create or replace temp table q as select expiration::int exp, strike, \"right\" cp, ms_of_day ms, bid, ask from read_parquet('{g[q]}', hive_partitioning = false) where date = {d}")
    con.execute(f"create or replace temp table b as select expiration::int exp, strike, \"right\" cp, ms_of_day ms, bid, ask from read_parquet([{','.join(chr(39) + g[p['path']] + chr(39) for p in bs)}], hive_partitioning = false, union_by_name = true) where date = {d}")
    show(con, f'{it} 不同的分钟', 'select ms / 3600000.0 h, count(*) n, count(*) filter (q.bid <> b.bid or q.ask <> b.ask) diff, median(abs((q.bid + q.ask) - (b.bid + b.ask)) / 2) filter (q.bid <> b.bid or q.ask <> b.ask) md from q join b using (exp, strike, cp, ms) group by 1 having diff > 0 order by 3 desc', 6)
    show(con, f'{it} 不同的那一分钟：1 分钟报价和它前后相邻分钟、1 秒报价和它前后相邻秒的中位差', """with x as (select q.exp, q.strike, q.cp, ms, (q.bid + q.ask) / 2 qm, (b.bid + b.ask) / 2 bm, q.bid qb, q.ask qa, b.bid bb, b.ask ba from q join b using (exp, strike, cp, ms) where q.bid <> b.bid or q.ask <> b.ask)
        select x.ms / 3600000.0 h, count(*) n, count(*) filter (qa = 0) q0, count(*) filter (ba = 0) b0, median(abs(qm - (p.bid + p.ask) / 2)) q_prev, median(abs(qm - (n.bid + n.ask) / 2)) q_next, median(abs(bm - (bp.bid + bp.ask) / 2)) b_prev, median(abs(bm - (bn.bid + bn.ask) / 2)) b_next, median(qa - qb) qw, median(ba - bb) bw
        from x left join q p on p.exp = x.exp and p.strike = x.strike and p.cp = x.cp and p.ms = x.ms - 60000 left join q n on n.exp = x.exp and n.strike = x.strike and n.cp = x.cp and n.ms = x.ms + 60000 left join b bp on bp.exp = x.exp and bp.strike = x.strike and bp.cp = x.cp and bp.ms = x.ms - 1000 left join b bn on bn.exp = x.exp and bn.strike = x.strike and bn.cp = x.cp and bn.ms = x.ms + 1000 group by 1 order by 2 desc""", 6)
    for v in g.values():
        Path(v).unlink(missing_ok=True)
