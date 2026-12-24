"""给剔除名单用：补漏的部分缺口清单里剩什么；日线、Greeks、持仓量当天合约数明显少于前后几天的标的·日。只打印位置和计数。"""
import json
from collections import Counter
from pathlib import Path

import common as C
from report_util import db

L = [r[0] for r in C.listing('_meta/repair/')]
print('文件', [p.rsplit('/', 1)[-1] for p in L][:80])
for f in ('_meta/repair/gaps.json', '_meta/repair/known_faults.json'):
    g = C.fetch_path([f], Path('dl'))
    R = json.load(open(g[f][0]))
    print('\n###', f, type(R).__name__, len(R), list(R)[:12] if isinstance(R, dict) else '')
    S = R if isinstance(R, list) else next((v for v in R.values() if isinstance(v, list)), None) or [dict(v, _k=k) if isinstance(v, dict) else {'_k': k, 'v': v} for k, v in R.items()]
    print('键', Counter(tuple(sorted(x)) if isinstance(x, dict) else type(x).__name__ for x in S).most_common(5))
    print('例', json.dumps(S[0], ensure_ascii=False)[:600])
    for x in S:
        print('GJ' if 'gaps' in f else 'KF', '|'.join(f'{k}={str(v)[:90]}' for k, v in x.items()) if isinstance(x, dict) else str(x)[:200], sep='\t')
con = db()
for nm, t in (('option_eod', 'bday_eod'), ('option_oi', 'bday_oi'), ('option_greeks_eod', 'bday_gk')):
    r = con.execute(f"""with o as (select sym, date, max(n) n from {t} where src in ('extra', 'partial') group by 1, 2), a as (select *, median(n) over (partition by sym order by date rows between 5 preceding and 1 preceding) p, median(n) over (partition by sym order by date rows between 1 following and 5 following) q,
        min(n) over (partition by sym order by date rows between 5 preceding and 1 preceding) p0, min(n) over (partition by sym order by date rows between 1 following and 5 following) q0 from o)
        select sym, date, n, p::int, q::int from a where least(p, q) >= 20 and n < 0.8 * least(p, q) and n < 0.9 * least(p0, q0) order by date, sym""").fetchall()
    print('\n### 合约数偏少', nm, len(r), Counter(x[1] for x in r).most_common(25))
    for i in range(0, min(len(r), 6000), 100):
        print('LO', nm, ' '.join(':'.join(map(str, x)) for x in r[i:i + 100]), sep='\t')
