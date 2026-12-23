"""按 STAGE 第一个词给出要跑的任务清单。"""
import json
from pathlib import Path

stage = (Path(__file__).resolve().parent / 'STAGE').read_text().split()[0]
Y = range(2016, 2027)
ALL = {
    'test': ['extract.py SOXL 2016', 'gex.py QQQ 2016'],
    'full': [f'extract.py {s} {y}' for s in ('SPXW', 'QQQ', 'SPY', 'IWM', 'SMH', 'SOXL') for y in Y] + [f'gex.py {r} {y}' for r in ('SPX', 'QQQ', 'SPY') for y in Y],
}
print('m=' + json.dumps(ALL[stage]))
