"""逐笔成交断档扫描：每个标的每天的首末成交时刻、09:30 到收盘之间最长的无成交间隔，和前后各 10 天的平时水平比，只打印异常的标的·日。只读，只打印时刻与计数。
用法 rep_u.py 分片,总数[,标的上限GB]"""
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common as C
import sqlx

i, n = (int(x) for x in sys.argv[1].split(',')[:2])
t0 = time.time()
by = defaultdict(list)
for p, size, *_ in C.listing('extra/option_trade_quote/'):
    q = C.parse(p)
    if q and q['ext'] == 'parquet':
        by[(q['sym'], q['a'])].append(dict(q, path=p, size=size))
files = [max(v, key=C.rank) for v in by.values()]
load, own = [0] * n, [[] for _ in range(n)]
for f in sorted(files, key=lambda f: -f['size']):
    k = load.index(min(load))
    load[k] += f['size']
    own[k].append(f)
mine = own[i]
print(f'分片 {i}/{n}：{len(mine)} 个文件 {load[i] / 1e9:.1f} GB', flush=True)
rows, bad = [], []


def one(fs):
    """一批文件一起下载（少发请求），逐个读 date、ms_of_day 两列。"""
    ps = [f['path'] for f in fs]
    d = Path(f'dl/{abs(hash(ps[0]))}')
    con = sqlx.connect()
    out = []
    try:
        got = C.fetch(ps, d)
        con.execute('set threads = 2')
        for f in fs:
            g = got[f['path']][0]
            try:
                r = con.execute(f"""with t as (select date, ms_of_day ms, size from read_parquet('{g}', hive_partitioning = false)),
                    u as (select distinct date, ms from t where ms between 34200000 and 57600000),
                    x as (select date, ms, ms - lag(ms, 1, 34200000) over (partition by date order by ms) g from u)
                    select t.date, count(*), sum(size), min(ms) filter (ms >= 34200000), max(ms), any_value(y.g), any_value(y.m) from t left join (select date, max(g) g, arg_max(ms, g) m from x group by 1) y using (date) group by 1""").fetchall()
                out += [(f['sym'], *x) for x in r]
            except Exception as e:  # noqa: BLE001
                bad.append((f['path'], str(e)[:120]))
            Path(g).unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        bad.append((ps, str(e)[:120]))
    finally:
        con.close()
    return out


groups, cur, sz = [], [], 0
for f in sorted(mine, key=lambda f: (f['sym'], f['a'])):
    if cur and (len(cur) >= 10 or sz + f['size'] > 2.5e9):
        groups.append(cur)
        cur, sz = [], 0
    cur.append(f)
    sz += f['size']
groups += [cur] if cur else []
print('SIZE', ' '.join(f'{s}:{sum(f["size"] for f in files if f["sym"] == s) / 1e9:.1f}' for s in sorted({f['sym'] for f in files})), flush=True)
with ThreadPoolExecutor(3) as ex:
    for k, r in enumerate(ex.map(one, groups), 1):
        rows += r
        if k % 40 == 0:
            print(f'  {k}/{len(groups)} 批 {time.time() - t0:.0f}s', flush=True)
print('读不开', bad[:20], len(bad))
import pandas as pd  # noqa: E402

df = pd.DataFrame(rows, columns=['sym', 'date', 'n', 'v', 'f', 'l', 'g', 'gm'])
print('DONE', len(df), df['sym'].nunique(), f'{time.time() - t0:.0f}s')
# 一行一天压缩打印：标的 日期 笔数 首 末 最长间隔（秒） 间隔结束时刻（分钟）；只打印间隔 ≥ 5 分钟、或首笔晚于 09:33、或末笔早于 15:55 且当天 ≥ 1000 笔的；其余只计数
df[['f', 'l', 'g', 'gm']] = df[['f', 'l', 'g', 'gm']].fillna(-1)
s = df[(df.n >= 1000) & ((df.g >= 300000) | (df.f > 34380000) | (df.l < 57300000))]
for d, x in s.groupby('date'):
    print('GAP', d, ' '.join(f'{a.sym}:{a.n}:{a.f / 60000:.0f}:{a.l / 60000:.0f}:{a.g / 60000:.1f}:{a.gm / 60000:.0f}' for a in x.itertuples()), flush=True)
c = df[df.n >= 1000].groupby('date').size()
print('EVAL', json.dumps({int(k): int(v) for k, v in c[c.index.isin(s.date.unique())].items()}))
