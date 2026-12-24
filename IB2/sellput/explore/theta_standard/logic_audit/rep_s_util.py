"""挑某标的某月某类数据最宽规格的那个文件。只读。有清单就直接用清单，不再列目录。"""
from pathlib import Path

import common as C

if not C.KNOWN:
    for _p in Path('prev').rglob('listing.tsv'):
        C.use_listing(_p)


def cands(ds, sym, ym):
    """这个月的所有候选文件，最宽的在前；旧规格被删掉时由长期规格 dte3650 顶上。"""
    pre = f'extra/{ds}/underlying={sym}/year={ym // 100}/'
    ps = [dict(q, path=p) for p in C.KNOWN if p.startswith(pre) for q in [C.parse(p)] if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b']]
    return [r['path'] for r in sorted(ps, key=lambda r: ('dte3650' in r['path'], [-x if isinstance(x, (int, float)) else x for x in C.rank(r)] if isinstance(C.rank(r), (tuple, list)) else -C.rank(r)))]


def grab(want, root):
    """{键: (数据集, 标的, 月)} → {键: 本地文件}。清单之后被删掉的文件，自动换下一个候选。"""
    left, out = {k: cands(*v) for k, v in want.items()}, {}
    while any(left.values()):
        now = {k: v[0] for k, v in left.items() if v}
        got = C.fetch(sorted(set(now.values())), Path(root))
        out |= {k: got[p][0] for k, p in now.items() if p in got}
        left = {k: v[1:] for k, v in left.items() if v and k not in out}
    return out


def pick(ds, sym, ym):
    pre = f'extra/{ds}/underlying={sym}/year={ym // 100}/'
    ps = []
    for p in ([x for x in C.KNOWN if x.startswith(pre)] if C.KNOWN else [r[0] for r in C.listing(pre)]):
        q = C.parse(p)
        if q and q['ext'] == 'parquet' and q['a'] <= ym <= q['b'] and 'dte3650' not in p:
            ps.append(dict(q, path=p))
    return max(ps, key=C.rank)['path'] if ps else None
