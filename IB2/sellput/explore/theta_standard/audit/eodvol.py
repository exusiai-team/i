"""tq 缺日的候选（标的, 年）读 EOD 的 date + volume，按日求和：当天全链成交量 0 就是合法的"无成交"空日。
只读涉及到的年文件（resolve 配额按文件计）。"""
import json, sys, collections, re
sys.path.insert(0, '.')
from rf import RangeFile
import pyarrow.parquet as pq, pyarrow.compute as pc
from concurrent.futures import ThreadPoolExecutor
M = json.load(open('classified.json', encoding='utf-8'))
need = {(m['sym'], m['day'] // 10000) for m in M if m['ds'] == 'option_trade_quote'}
L = json.load(open('listing.json', encoding='utf-8'))
fs = [x for x in L if x['path'].startswith('extra/option_eod/') and x['path'].endswith('.parquet')
      and (x['path'].split('/')[2].split('=')[1], int(x['path'].split('/')[3].split('=')[1])) in need]
print('pairs', len(need), 'files', len(fs), flush=True)
def one(x):
    pf = pq.ParquetFile(RangeFile(x['path'], x['size']))
    names = pf.metadata.schema.names
    col = 'volume' if 'volume' in names else ('count' if 'count' in names else None)
    t = pf.read(columns=['date', col])
    g = t.group_by('date').aggregate([(col, 'sum')])
    return x['path'].split('/')[2].split('=')[1], dict(zip(g.column('date').to_pylist(), g.column(col + '_sum').to_pylist())), col
out = {}
with ThreadPoolExecutor(8) as ex:
    for s, d, col in ex.map(one, fs):
        out.setdefault(s, {}).update({str(k): v for k, v in d.items()})
json.dump(out, open('eodvol.json', 'w'))
print('col', col, 'syms', len(out))
