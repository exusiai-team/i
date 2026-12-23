"""只读：列出本研究要用的几只标的在 bucket 里的文件大小，并读几个文件的列名与行组结构（不打印任何报价）。"""
import re
import sys
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq
from huggingface_hub import HfApi

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rf  # noqa: E402

WANT = {'option_eod': ['SPX', 'SPXW', 'QQQ', 'SPY', 'IWM', 'SMH', 'SOXL'],
        'option_oi': ['SPX', 'SPXW', 'QQQ', 'SPY', 'IWM', 'SMH', 'SOXL'],
        'option_quote_1m': ['SPXW', 'QQQ', 'SPY', 'IWM', 'SMH', 'SOXL'],
        'option_greeks1_1m': ['SPXW'],
        'yf_daily': ['_GSPC', '_VIX', '_VIX3M', 'QQQ', 'SPY', 'IWM', 'SMH', 'SOXL'],
        'ohlc_1m': ['QQQ', 'SOXL']}
api = HfApi()
for ds, syms in WANT.items():
    for s in syms:
        t = [x for x in api.list_bucket_tree(rf.BUCKET, prefix=f'extra/{ds}/underlying={s}', recursive=True) if getattr(x, 'size', None) is not None]
        by = defaultdict(lambda: [0, 0])
        for x in t:
            y = re.search(r'year=(\d+)', x.path)
            k = y.group(1) if y else '-'
            by[k][0] += 1
            by[k][1] += x.size
        print('LIST', ds, s, ' '.join(f'{k}:{n}/{b / 1e6:.0f}MB' for k, (n, b) in sorted(by.items())), flush=True)
        pqs = sorted((x for x in t if x.path.endswith('.parquet')), key=lambda x: x.path)
        for x in ([pqs[0], pqs[-1]] if s in ('SPXW', 'SOXL', '_GSPC', 'QQQ') and pqs else []):
            f = pq.ParquetFile(rf.RangeFile(x.path, x.size))
            m = f.metadata
            print('  FILE', x.path, x.size, 'rows', m.num_rows, 'groups', m.num_row_groups)
            print('  SCHEMA', ', '.join(f'{c.name}:{c.type}' for c in f.schema_arrow))
            rg = m.row_group(0)
            for i in range(rg.num_columns):
                c = rg.column(i)
                st = c.statistics
                if c.path_in_schema in ('date', 'timestamp', 'created', 'expiration', 'ms_of_day', 'right'):
                    print('   ', c.path_in_schema, c.physical_type, c.total_compressed_size, (st.min, st.max) if st and st.has_min_max else None)
