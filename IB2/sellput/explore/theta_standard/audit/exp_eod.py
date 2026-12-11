"""ref 里没有到期日清单的标的：从远端 EOD（dte120）文件读 expiration 列。"""
import json, sys
sys.path.insert(0, '.')
from rf import RangeFile
import pyarrow.parquet as pq
from concurrent.futures import ThreadPoolExecutor
L = json.load(open('listing.json', encoding='utf-8'))
have = {p.split('_')[0] for p in __import__('os').listdir('ref')}
fs = [x for x in L if x['path'].startswith('extra/option_eod/') and x['path'].endswith('.parquet')
      and x['path'].split('/')[2].split('=')[1] not in have]
def one(x):
    pf = pq.ParquetFile(RangeFile(x['path'], x['size']))
    return x['path'].split('/')[2].split('=')[1], set(pf.read(columns=['expiration']).column(0).unique().to_pylist())
out = {}
with ThreadPoolExecutor(16) as ex:
    for s, e in ex.map(one, fs):
        out.setdefault(s, set()).update(int(v) for v in e)
json.dump({k: sorted(v) for k, v in out.items()}, open('exp_eod.json', 'w'))
print({k: (len(v), min(v), max(v)) for k, v in out.items()})
