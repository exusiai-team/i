"""挑某标的某月某类数据最宽规格的那个文件。只读。"""
import common as C


def pick(ds, sym, ym):
    ps = []
    for p, *_ in C.listing(f'extra/{ds}/underlying={sym}/year={ym // 100}/'):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and 'dte3650' not in p:
            ps.append(dict(q, path=p))
    return max(ps, key=C.rank)['path'] if ps else None
