"""挑某标的某月某类数据最宽规格的那个文件。只读。有清单就直接用清单，不再列目录。"""
from pathlib import Path

import common as C

if not C.KNOWN:
    for _p in Path('prev').rglob('listing.tsv'):
        C.use_listing(_p)


def pick(ds, sym, ym):
    pre = f'extra/{ds}/underlying={sym}/year={ym // 100}/'
    ps = []
    for p in ([x for x in C.KNOWN if x.startswith(pre)] if C.KNOWN else [r[0] for r in C.listing(pre)]):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and 'dte3650' not in p:
            ps.append(dict(q, path=p))
    return max(ps, key=C.rank)['path'] if ps else None
