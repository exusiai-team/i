import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import time
from _base import *
daily, q, feats, ch = load()
t0 = time.time()
sp = replace(SP.FINAL, min_vol=0, max_rel_spread=9.9, min_vol_long=0)
tr, paths = SP.make_trades(ch, daily, sp, date(2024,1,2), date(2026,9,24))
print(time.time()-t0, tr.height, SP.filled(tr).height)
print(tr.columns)
