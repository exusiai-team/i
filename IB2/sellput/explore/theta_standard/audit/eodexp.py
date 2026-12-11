"""真缺候选里 dte 有上限的（标的, 年）：读 EOD 的 date + expiration，求每天已挂牌的最近到期日（≥ 当天）。
解决"到期日清单里有、但那只周度合约当天还没挂牌"的误报。"""
import json, sys
sys.path.insert(0, '.')
from rf import RangeFile
import pyarrow.parquet as pq, pyarrow.compute as pc, pyarrow as pa
from concurrent.futures import ThreadPoolExecutor
M = json.load(open('classified.json', encoding='utf-8'))
need = {(m['sym'], m['day'] // 10000) for m in M if not m['legit'] and m['dte'] is not None and m['ds'] != 'option_eod'}
L = json.load(open('listing.json', encoding='utf-8'))
fs = [x for x in L if x['path'].startswith('extra/option_eod/') and x['path'].endswith('.parquet')
      and (x['path'].split('/')[2].split('=')[1], int(x['path'].split('/')[3].split('=')[1])) in need]
print('pairs', len(need), 'files', len(fs), flush=True)
def one(x):
    t = pq.ParquetFile(RangeFile(x['path'], x['size'])).read(columns=['date', 'expiration'])
    t = t.filter(pc.greater_equal(t['expiration'], t['date']))
    g = t.group_by('date').aggregate([('expiration', 'min')])
    return x['path'].split('/')[2].split('=')[1], dict(zip(g['date'].to_pylist(), g['expiration_min'].to_pylist()))
out = {}
with ThreadPoolExecutor(8) as ex:
    for s, d in ex.map(one, fs):
        out.setdefault(s, {}).update({str(k): v for k, v in d.items()})
json.dump(out, open('eodexp.json', 'w')); print('syms', len(out))
