"""旧规格并进宽规格文件的 52 个：补的那几天现在缺什么。每天看合约数、到期天数范围、重复、全 0、买价高于卖价，和前后两天都有而当天没有的合约。只打印计数。"""
from pathlib import Path

import common as C
import sqlx

W = """
extra/option_eod/underlying=EWZ/year=2020/EWZ_eod_dte3650_202001-202012.parquet 20200203,20200219,20200304,20200306
extra/option_eod/underlying=GME/year=2020/GME_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=GOOGL/year=2020/GOOGL_eod_dte3650_202001-202012.parquet 20200210,20200501
extra/option_eod/underlying=INTC/year=2020/INTC_eod_dte3650_202001-202012.parquet 20200110,20200501
extra/option_eod/underlying=NFLX/year=2020/NFLX_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=NVDA/year=2020/NVDA_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=QQQ/year=2020/QQQ_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=SPY/year=2022/SPY_eod_dte3650_202201-202212.parquet 20220812
extra/option_oi/underlying=AVGO/year=2020/AVGO_oi_dte3650_202001-202012.parquet 20200501
extra/option_quote_1m/underlying=EWZ/year=2020/month=02/EWZ_quote_1m_0930-1600_dte45_202002.parquet 20200219
extra/option_quote_1m/underlying=HYG/year=2020/month=05/HYG_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_quote_1m/underlying=PYPL/year=2020/month=05/PYPL_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_quote_1m/underlying=TQQQ/year=2020/month=05/TQQQ_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_quote_1m/underlying=UNH/year=2020/month=05/UNH_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_eod/underlying=BAC/year=2020/BAC_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=MARA/year=2020/MARA_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=MSFT/year=2020/MSFT_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=UNH/year=2020/UNH_eod_dte3650_202001-202012.parquet 20200501
extra/option_quote_1m/underlying=BA/year=2024/month=06/BA_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=EWZ/year=2022/month=06/EWZ_quote_1m_0930-1600_dte45_202206.parquet 20220624
extra/option_quote_1m/underlying=TLT/year=2020/month=05/TLT_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_eod/underlying=AVGO/year=2020/AVGO_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=BABA/year=2020/BABA_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=NIO/year=2020/NIO_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=PYPL/year=2020/PYPL_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=TLT/year=2020/TLT_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=TSLA/year=2020/TSLA_eod_dte3650_202001-202012.parquet 20200501
extra/option_quote_1m/underlying=EWZ/year=2024/month=06/EWZ_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=XOM/year=2020/month=05/XOM_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_eod/underlying=AAPL/year=2020/AAPL_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=AMZN/year=2020/AMZN_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=EEM/year=2020/EEM_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=EWZ/year=2022/EWZ_eod_dte3650_202201-202212.parquet 20220624
extra/option_eod/underlying=FB/year=2020/FB_eod_dte3650_202001-202012.parquet 20200306
extra/option_eod/underlying=HYG/year=2020/HYG_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=JPM/year=2020/JPM_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=NKE/year=2020/NKE_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=PFE/year=2020/PFE_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=SNAP/year=2020/SNAP_eod_dte3650_202001-202012.parquet 20200501
extra/option_eod/underlying=XOM/year=2020/XOM_eod_dte3650_202001-202012.parquet 20200501
extra/option_quote_1m/underlying=COST/year=2024/month=06/COST_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=CRWD/year=2024/month=06/CRWD_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=GME/year=2020/month=05/GME_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_quote_1m/underlying=JPM/year=2020/month=05/JPM_quote_1m_0930-1600_dte45_202005.parquet 20200501
extra/option_quote_1m/underlying=MARA/year=2024/month=06/MARA_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=NIO/year=2024/month=06/NIO_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=PANW/year=2024/month=06/PANW_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=SMCI/year=2024/month=06/SMCI_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=SOFI/year=2024/month=06/SOFI_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=SQQQ/year=2024/month=06/SQQQ_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=UVXY/year=2024/month=06/UVXY_quote_1m_0930-1600_dte45_202406.parquet 20240621
extra/option_quote_1m/underlying=XBI/year=2024/month=06/XBI_quote_1m_0930-1600_dte45_202406.parquet 20240621
""".strip().splitlines()
con = sqlx.connect()
for p in {x.split()[0].rsplit('/', 1)[0] + '/' for x in W}:
    for r in C.listing(p):
        C.KNOWN[r[0]] = (r[1], r[2])
G = C.fetch_path([x.split()[0] for x in W], Path('dl'))
for x in W:
    p, ds = x.split()
    if p not in G:
        print('没有文件', p)
        continue
    f, m1 = G[p][0], 'quote_1m' in p
    con.execute(f"create or replace table a as select date::int d, expiration::int e, strike k, \"right\" x, count(*) n" + (", count(distinct ms_of_day) nd, count(*) filter (ask > 0) v, count(*) filter (bid > ask and ask > 0) cr" if m1 else ", 1 nd, 1 v, 0 cr") + f" from read_parquet('{f}') group by all")
    con.execute("create or replace table b as select *, date_diff('day', strptime(d::varchar, '%Y%m%d'), strptime(e::varchar, '%Y%m%d')) t from a")
    for d in map(int, ds.split(',')):
        pn = con.execute('select (select max(d) from b where d < ?), (select min(d) from b where d > ?)', [d, d]).fetchone()
        s = [con.execute(f"select count(*), count(*) filter (t <= 10), count(*) filter (t between 11 and 45), count(*) filter (t > 45), min(t), max(t), sum(n - nd){'' if m1 else ' + sum(n - 1)'}, count(*) filter (v = 0), sum(cr), min(n), max(n) from b where d = ?", [q]).fetchone() if q else None for q in (d, *pn)]
        miss = con.execute('select count(*), count(*) filter (q.t <= 10), count(*) filter (q.t between 11 and 45), count(*) filter (q.t > 45), min(q.t), max(q.t) from b q join b r using (e, k, x) where q.d = ? and r.d = ? and not exists (select 1 from b z where z.d = ? and z.e = q.e and z.k = q.k and z.x = q.x)', [pn[0], pn[1], d]).fetchone() if all(pn) else None
        print('BK', p.split('/')[1], p.split('/')[2].split('=')[1], d, '当天', s[0], '前', pn[0], s[1] and s[1][:4], '后', pn[1], s[2] and s[2][:4], '前后有当天没有', miss, sep='\t')
