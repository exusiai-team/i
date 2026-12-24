"""剔除名单核对：补漏清单说整天没有的，扫描结果里是不是真的一行都没有；反过来有没有前后都有、中间缺一天却没在清单里的。只打印计数和位置。"""
import json
from collections import Counter
from pathlib import Path

import common as C
from report_util import db

con = db()
g = C.fetch_path(['_meta/repair/remaining.json'], Path('dl'))
R = json.load(open(g['_meta/repair/remaining.json'][0]))
R = R if isinstance(R, list) else next(v for v in R.values() if isinstance(v, list))
K = {(x['rel'].split('/')[0], x['rel'].split('/')[1].split('=')[1], int(str(d).replace('-', ''))) for x in R for d in x.get('days') or []}
con.execute("""create table h as select 'option_eod' ds, sym, date from bday_eod where src in ('extra', 'partial') union select 'option_oi', sym, date from bday_oi where src in ('extra', 'partial') union select 'option_greeks_eod', sym, date from bday_gk where src in ('extra', 'partial')
    union select case kind when 'quote_1m' then 'option_quote_1m' when 'quoteb_1s' then 'option_quoteb_1s' when 'tq' then 'option_trade_quote' else 'option_greeks1_1m' end, sym, date from bday_q union select 'option_trade_quote', sym, date from bday_te where tcnt > 0""")
H = {ds: set(con.execute(f"select sym, date from h where ds = '{ds}'").fetchall()) for (ds,) in con.execute('select distinct ds from h').fetchall()}
print({k: len(v) for k, v in H.items()})
bad = [k for k in K if (k[1], k[2]) in H.get(k[0], ())]
print('清单', len(K), Counter(k[0] for k in K))
print('清单说缺、其实有行', len(bad), Counter(k[0] for k in bad), sorted(bad)[:20])
if bad:
    for i in range(0, len(bad), 60):
        print('HAVE', ' '.join(':'.join(map(str, k)) for k in sorted(bad)[i:i + 60]))
con.execute("create table td as select date, row_number() over (order by date)::int i from (select date from h where ds = 'option_eod' group by 1 having count(*) > 200)")
m = con.execute("""with x as (select h.ds, h.sym, td.i, td.date, lag(td.i) over (partition by ds, sym order by td.i) p from h join td using (date))
    select x.ds, x.sym, t.date from x join td t on t.i > x.p and t.i < x.i where x.i - x.p between 2 and 6""").fetchall()
un = [k for k in m if tuple(k) not in K]
print('前后都有、中间缺 1 到 5 天', len(m), '不在清单里', len(un), Counter(k[0] for k in un), Counter(k[2] for k in un).most_common(12))
un.sort()
for i in range(0, min(len(un), 4000), 80):
    print('UN', ' '.join(':'.join(map(str, k)) for k in un[i:i + 80]))
