import time
import s01_verticals as s
t0=time.time(); s._init(); print("load", time.time()-t0)
for cfg in [((1,1,1),"put",0.10,0.01), ((30,27,33),"put",0.15,0.02), ((7,6,8),"ic",0.10,0.01)]:
    t0=time.time(); rows, arr = s.run_cfg(cfg); print(cfg, f"{time.time()-t0:.1f}s", len(rows))
    for r in rows: print({k: (round(v,3) if isinstance(v,float) else v) for k,v in r.items() if k in ("name","n","win","is_ann","is_mdd","is_sharpe","avg_credit_risk")})
