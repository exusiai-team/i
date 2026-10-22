"""旧代码 + 旧路径 vs 新代码 + hive（模拟删除旧路径后）：同一变体、同一窗口的回测三张表逐表比较，并列出汇总指标。

用法：python -B compare_runs.py <old IB2 根> <new IB2 根> <窗口> 变体...
"""
import sys
from pathlib import Path

import polars as pl

old, new, window, variants = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
sys.path.insert(0, str(new))
from scripts.engine.result import Result  # noqa: E402
from scripts.evaluate import metrics  # noqa: E402

rows = []
for v in variants:
    a, b = (Result.load(r / 'scripts' / '_cache' / 'results' / f'{v}_{window}_25000') for r in (old, new))
    row = {'variant': v}
    for t in ('equity', 'trades', 'events'):
        x, y = getattr(a, t), getattr(b, t)
        row[t] = 'same' if x.equals(y) else f'DIFF {x.height}/{y.height}'
    for tag, r in (('old', a), ('new', b)):
        m = metrics.summary(r)
        row |= {f'{tag}_cagr': round(m['cagr'], 4), f'{tag}_dd': round(m['maxdd'], 4),
                f'{tag}_calmar': None if m['calmar'] is None else round(m['calmar'], 3), f'{tag}_trades': r.trades.height}
    rows.append(row)
with pl.Config(tbl_rows=-1, tbl_cols=-1, tbl_width_chars=250):
    print(pl.DataFrame(rows))
