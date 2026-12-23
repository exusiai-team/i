"""原文件特写：改名找回的数据有没有接错公司；EOD 报价交叉、负价、离谱价格、收盘价在高低价之外的行长什么样。只读，只打印分布与少量键（不打印整行报价）。"""
from pathlib import Path

import common as C
import sqlx
from report_util import db, show
from sqlx import lst

con = db()
sqlx.macros(con) if hasattr(sqlx, 'macros') else None
show(con, '改名找回：代码不是原代码加数字的', "select sym, codes, count(distinct date) d, min(date), max(date), sum(n) n, sum(in_prev) ip, sum(in_next) inx, max(und) u, max(und_prev) up, max(und_next) un from bday_rm where kind in ('eod', 'greekseod') and not regexp_matches(codes, '^(' || sym || '[0-9],?)+$') group by all order by 1", 60)
show(con, '改名找回：全部映射概况', "select count(distinct (sym, date)) sd, count(distinct (sym, date)) filter (regexp_matches(codes, '^(' || sym || '[0-9],?)+$')) numbered from bday_rm")
c2 = sqlx.connect()


def get(ps):
    return {k: v[0] for k, v in C.fetch(ps, Path('dl')).items()}


def eod(sym, ym, root='extra/'):
    ps = []
    for p, *_ in C.listing(f'{root}option_eod/underlying={sym}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b']:
            ps.append(dict(q, path=p))
    return get([max(ps, key=C.rank)['path']]) if ps else {}


def rd(fs, name):
    c2.execute(f"create or replace temp view {name} as select *, expiration::int exp, \"right\" cp from read_parquet({lst(list(fs.values()))}, union_by_name = true, hive_partitioning = false)")


a, b = eod('SMAR', 201811, 'remapped/'), eod('SM', 201811)
print('SMAR/SM 文件', list(a), list(b))
if a and b:
    rd(a, 'a')
    rd(b, 'b')
    show(c2, 'SMAR 2018-11-07 找回的行和 SM 自己的行', "select count(*) n, count(b.date) in_sm, count(*) filter (a.bid = b.bid and a.ask = b.ask and a.volume = b.volume) same from a left join b on a.date = b.date and a.exp = b.exp and a.strike = b.strike and a.cp = b.cp where a.date = 20181107")
    show(c2, 'SM 自己当天有几行', "select count(*), count(distinct exp) from b where date = 20181107")


def cross(sym, d):
    e = eod(sym, d // 100)
    qs = [dict(C.parse(p), path=p) for p, *_ in C.listing(f'extra/option_quote_1m/underlying={sym}/year={d // 10000}/') if p.endswith('.parquet') and 'dte45' in p and C.parse(p) and C.parse(p)['a'] == d // 100]
    q = get([max(qs, key=C.rank)['path']]) if qs else {}
    rd(e, 'e')
    show(c2, f'{sym} {d} EOD 交叉', f"select count(*) n, count(*) filter (bid > ask and ask > 0) crossed, median(bid - ask) filter (bid > ask and ask > 0) med, count(distinct exp) filter (bid > ask and ask > 0) exps, count(*) filter (bid > ask and ask > 0 and volume > 0) with_vol, mode(created_ms_of_day) / 3600000.0 cr, count(distinct bid_exchange) bx, mode(bid_exchange) filter (bid > ask) mbx, mode(ask_exchange) filter (bid > ask) max_, mode(bid_condition) filter (bid > ask) bc, mode(ask_condition) filter (bid > ask) ac from e where date = {d}")
    if q:
        rd(q, 'q')
        show(c2, f'{sym} {d} 1 分钟报价：交叉最多的分钟', f"select ms_of_day / 3600000.0 h, count(*) n, count(*) filter (bid > ask and ask > 0) crossed from q where date = {d} group by 1 order by 3 desc limit 5")
        show(c2, f'{sym} {d} EOD 交叉的合约，在 1 分钟报价收盘时', f"select ms_of_day / 3600000.0 h, count(*) n, count(*) filter (q.bid > q.ask) crossed, count(*) filter (q.bid = e.bid and q.ask = e.ask) same, count(*) filter (q.bid = e.bid) same_bid, count(*) filter (q.ask = e.ask) same_ask from q join e using (date, exp, strike, cp) where date = {d} and e.bid > e.ask and e.ask > 0 and ms_of_day in (57540000, 57600000, 57660000, 58440000, 58500000) group by 1 order by 1")


for s, d in (('RUTW', 20260324), ('RUTW', 20260313), ('NVDA', 20250404), ('MSTR', 20250404), ('AMD', 20261029)):
    cross(s, d)
e = eod('RUTW', 202602)
rd(e, 'e')
show(c2, 'RUTW 负价', "select date, exp, strike, cp, volume, count, bid < 0 nb, ask < 0 na, close < 0 nc, low < 0 nl from e where least(open, high, low, close, bid, ask) < 0 limit 12")
rd({**eod('SPX', 202502), **eod('SPX', 202505)}, 'e')
show(c2, 'SPX 2025 价格 > 2 万', "select date, count(*) n, count(distinct exp) x, min(exp), max(exp), min(strike), max(strike), count(*) filter (volume > 0) nv, count(*) filter (bid > 20000) b, count(*) filter (ask > 20000) a, count(*) filter (close > 20000) c from e where greatest(bid, ask, close) > 20000 group by 1 order by 1")
rd(eod('AMZN', 201811), 'e')
show(c2, 'AMZN 2018 收盘价在高低价外', "select date, exp, strike, cp, volume, count, close > high above, close < low below from e where volume > 0 and (close > high + 0.01 or close < low - 0.01) limit 15")
rd(eod('HIMS', 202602), 'e')
show(c2, 'HIMS 2026-02-09 看跌 bid 高于行权价', "select date, count(*) n, count(*) filter (cp = 'P' and bid > strike) bad, min(strike) filter (cp = 'P' and bid > strike), max(strike) filter (cp = 'P' and bid > strike) from e where date between 20260205 and 20260211 group by 1 order by 1")
