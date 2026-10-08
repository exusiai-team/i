import numpy as np, polars as pl, hedge as H
env = H.HEnv()
for sym in ("IWM","SPY"):
    q = pl.read_parquet(H.OPT/"_enriched"/f"{sym}_dte50.parquet", columns=["date","expiration","strike","right","delta","bid","ask"]).filter(pl.col("right")=="P")
    for m in (0.05,0.07):
        h = env.hedges("readme",0.5,sym,m); ds=[];sp=[]
        for t,tr in h.items():
            r = q.filter((pl.col("date")==t)&(pl.col("expiration")==tr.legs[0].exp)&(pl.col("strike")==tr.legs[0].strike))
            ds.append(r["delta"][0]); sp.append(r["ask"][0]-r["bid"][0])
        itm = np.mean([x.pnl[1] > 0 - 1e-9 and (x.pnl[1] + x.info["entry"]*100) > 0 for x in h.values()])
        print(sym,m,"mean delta",np.nanmean(ds),"mean spread",np.mean(sp),"mean entry",np.mean([x.info["entry"] for x in h.values()]),
              "n ITM",sum(1 for x in h.values() if x.pnl[1] > -x.info["entry"]*0 and x.pnl[1] + x.risk*0 > (-1e9) and x.legs[0].strike > 0 and x.pnl[1] != round(x.pnl[1],10)*0 and False), 
              "n payoff>0", sum(1 for x in h.values() if x.pnl[1] > (-x.info['entry']*100)*0 - 0 and x.pnl[1] > -1e-9 ))
        pn = [x.pnl.sum() for x in h.values()]; print("   per-contract total pnl mean", np.mean(pn), "sum", np.sum(pn), "max", np.max(pn))
