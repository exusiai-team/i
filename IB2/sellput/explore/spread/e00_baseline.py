import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import time; t0=time.time()
from _base import *
daily, q, feats, ch = load()
print("loaded", time.time()-t0, daily["date"].min(), daily["date"].max(), q.height)
for name, per in (("dev", SP.DEV), ("rep", SP.REPORT)):
    tr, eq, acct = SP.backtest(ch, daily, feats, period=per)
    m = SP.metrics(eq, acct)
    print(name, {k: (round(v,4) if isinstance(v,float) else v) for k,v in m.items() if k in ("total_return","cagr","max_dd","sharpe","trades","win_rate","avg_at_risk","fees")})
print(time.time()-t0)
