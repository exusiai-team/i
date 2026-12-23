"""2024-06-21 的 1 分钟报价：哪些核心标的的 dte45 文件缺这一天、有没有登记。只读，只打印计数。"""
import json
from pathlib import Path

import common as C
import sqlx

con = sqlx.connect()
rows = []
for p, size, *_ in C.listing('extra/option_quote_1m/'):
    q = C.parse(p)
    if q and q['ext'] == 'parquet' and q['a'] <= 202406 <= q['b']:
        rows.append(dict(q, path=p, size=size))
print('202406 的 1 分钟文件', len(rows), flush=True)
meta = [p for p, *_ in C.listing('_meta/repair/')]
g = C.fetch(meta, Path('dl'))
for p, v in g.items():
    try:
        t = open(v[0], encoding='utf-8').read()
    except Exception:  # noqa: BLE001
        continue
    if '20240621' in t or '2024-06-21' in t:
        print('登记里提到', p, t.count('20240621') + t.count('2024-06-21'))
        try:
            j = json.loads(t)
            j = j if isinstance(j, list) else [x for w in j.values() if isinstance(w, list) for x in w] if isinstance(j, dict) else []
            print('   例', [json.dumps(x, ensure_ascii=False)[:200] for x in j if '20240621' in json.dumps(x) or '2024-06-21' in json.dumps(x)][:4])
        except Exception as e:  # noqa: BLE001
            print('   ', str(e)[:80])
for i in range(0, len(rows), 8):
    b = rows[i:i + 8]
    got = C.fetch([r['path'] for r in b], Path('dl'))
    for r in b:
        f = got[r['path']][0]
        n, m, d = con.execute(f"select count(distinct (expiration, strike, \"right\")) filter (date = 20240621), count(distinct (expiration, strike, \"right\")) filter (date = 20240620), count(distinct date) from read_parquet('{f}', hive_partitioning = false) where date between 20240617 and 20240628").fetchone()
        if n < 0.5 * m:
            print('LACK', r['sym'], r['spec'], '6-21 合约', n, '6-20 合约', m, '6-17 到 6-28 天数', d, r['path'].rsplit('/', 1)[1], flush=True)
        Path(f).unlink()
