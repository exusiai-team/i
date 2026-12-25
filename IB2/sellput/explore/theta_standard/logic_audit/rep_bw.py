"""并回官方文件后仍不对的 3 个 Greeks 日：和日线比合约数、和期权平价推出的价格比标的价（只出比例和计数）。"""
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import common as C
import rep_s_util as U

con = duckdb.connect()
for s in sys.argv[1].split(','):
    f = {}
    for ds in ('option_greeks_eod', 'option_eod'):
        for p in U.cands(ds, s, 201908):
            got = C.fetch_path([p], Path('dl'))
            if p in got:
                f[ds] = got[p][0]
                break
    for d in (20190823, 20190826, 20190827, 20190828, 20190829):
        n = {k: con.execute(f"select count(distinct (expiration, strike, \"right\")), count(distinct expiration) from read_parquet('{v}', hive_partitioning = false) where date::int = {d}").fetchone() for k, v in f.items()}
        r = con.execute(f"""with a as (select expiration, strike, "right" r, (bid + ask) / 2 m, underlying_price u from read_parquet('{f['option_greeks_eod']}', hive_partitioning = false) where date::int = {d} and bid > 0 and ask > 0)
            select median((c.strike + c.m - p.m) / c.u), count(*), count(distinct c.u) from a c join a p using (expiration, strike) where c.r[1] = 'C' and p.r[1] = 'P' and abs(c.m - p.m) < 0.25 * c.strike""").fetchone()
        u = con.execute(f"select median(underlying_price) from read_parquet('{f['option_greeks_eod']}', hive_partitioning = false) where date::int = {d}").fetchone()[0]
        b = con.execute(f"select median(underlying_price) from read_parquet('{f['option_greeks_eod']}', hive_partitioning = false) where date::int = 20190826").fetchone()[0]
        print('BW', s, d, '合约和到期', n, '平价推出的价/标的价', r, '标的价比 08-26', u and b and round(u / b, 3), sep='\t', flush=True)
