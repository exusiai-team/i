"""N3: same-expiry long call added to bounded B4 put spreads, offline."""
from __future__ import annotations
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import polars as pl
import common as C
import run_research as R
import n2_screen as N

REG=Path(__file__).with_name("n3_registry.json")
OUT=C.OUT/"n3_upside"

def payoff(legs,spot):
    return 100*sum(l.qty*(max(l.strike-spot,0) if l.right=="P" else max(spot-l.strike,0)) for l in legs)

def risk(legs,cost):
    assert sum(l.qty for l in legs if l.right=="C")>=0,"unbounded short calls"
    knots=sorted({0.0,*(l.strike for l in legs)})
    points=knots+[max(0.0,np.nextafter(k,-np.inf)) for k in knots if k>0]+[np.nextafter(k,np.inf) for k in knots]+[knots[-1]*2]
    fee=N.FEE*sum(abs(l.qty) for l in legs)
    return max(cost+fee+N.FEE*sum(abs(l.qty) for l in legs if (l.strike>s if l.right=="P" else s>l.strike))-payoff(legs,s) for s in points)

def call_trade(book,source,delta):
    from bt import Leg
    d,e=source.t0,source.legs[0].exp
    chain=book.chain(d,e,"C").filter(pl.col("delta").is_finite() & (pl.col("ask")>=pl.col("bid")))
    if chain.is_empty():
        return None,"missing_chain"
    pick=min(chain.to_dicts(),key=lambda r:(abs(r["delta"]-delta),r["strike"]))
    leg=Leg(e,"C",pick["strike"],1)
    tr=book.open(d,[leg])
    if tr is None:
        return None,"invalid_trade"
    series=book.series(leg)
    for t in source.dates[:-1]:
        q=series.get(t)
        if q is None or not all(np.isfinite(q[k]) for k in ("bid","ask","mid")) or q["bid"]<0 or q["ask"]<q["bid"]:
            return None,"missing_or_invalid_quote"
    tr=book.realize(tr,book.path(tr))
    if tr.exit!="expiry" or tr.dates!=source.dates:
        return None,"calendar_mismatch"
    spot=book.settle[e]
    tr.pnl[-1]-=N.FEE*(spot>leg.strike)
    assert abs(tr.total-(payoff(tr.legs,spot)-tr.cost0-N.FEE-N.FEE*(spot>leg.strike)))<1e-8
    return tr,None

def main():
    cfg=json.loads(REG.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True,exist_ok=True)
    freeze=OUT/"freeze.json"
    reg_hash=C.sha256(REG)
    if freeze.exists():
        assert json.loads(freeze.read_text(encoding="utf-8"))["registry_sha256"]==reg_hash
    else:
        C.write_json(freeze,dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(),registry_sha256=reg_hash,source_sha256=C.sha256(__file__)))
    cx=R.ctx()
    sys.path.insert(0,str(C.OPT))
    from bt import Book,COLS
    path=C.OPT/"_enriched"/"IWM_dte50.parquet"
    digest=C.sha256(path)
    q=pl.scan_parquet(path).filter((pl.col("right")=="C") & (pl.col("date")>=C.CAL_START) & (pl.col("date")<=C.CAL_END) & ((pl.col("expiration")-pl.col("date")).dt.total_days()<=5)).select(COLS).collect()
    streams=list(json.loads(N.REG.read_text(encoding="utf-8"))["target_streams"])
    rows,details,skips,cache=[],[],[],{}
    for slip in cfg["slips"]:
        book=Book(q,cx.spot["IWM"],fee=N.FEE,slip=slip)
        for basis in cfg["basis"]:
            sources=[t for t in cx.trades("B4",basis,slip) if t.info["stream"] in streams and t.exit=="expiry" and t.dates[-1]<=C.CAL_END]
            for delta in cfg["call_deltas"]:
                pairs=[]
                for cached in sources:
                    s=N.baseline_with_expiry_fees(cached,book.settle[cached.dates[-1]])
                    key=(slip,s.t0,s.legs[0].exp,delta)
                    if key not in cache:
                        cache[key]=call_trade(book,s,delta)
                    call,reason=cache[key]
                    if call is None:
                        skips.append(dict(slip=slip,basis=basis,delta=delta,date=s.t0,stream=s.info["stream"],reason=reason))
                        continue
                    legs=s.legs+call.legs
                    nrisk=risk(legs,s.cost0+call.cost0)
                    brisk=N.exact_risk(s.legs,s.cost0)
                    npnl=s.total+call.total
                    assert npnl>=-nrisk-1e-8
                    pairs.append((s,npnl/nrisk,s.total/brisk))
                    details.append(dict(slip=slip,basis=basis,delta=delta,stream=s.info["stream"],entry=s.t0,expiry=s.dates[-1],call_strike=call.legs[0].strike,call_cost=call.cost0,call_pnl=call.total,base_pnl=s.total,pnl=npnl,risk=nrisk,base_risk=brisk))
                for stream in streams:
                    pp=[(s,a,b) for s,a,b in pairs if s.info["stream"]==stream]
                    if not pp:
                        continue
                    a=N.describe([a for s,a,b in pp]);b=N.describe([b for s,a,b in pp])
                    coverage=len(pp)/sum(s.info["stream"]==stream for s in sources)
                    passed=coverage>=0.95 and a["mean"]>=b["mean"] and a["reward_risk"]>=b["reward_risk"] and a["worst3"]>=b["worst3"]
                    rows.append(dict(slip=slip,basis=basis,delta=delta,stream=stream,coverage=coverage,passed=passed,**{"new_"+k:v for k,v in a.items()},**{"base_"+k:v for k,v in b.items()}))
        del book
    eligible=[dict(delta=d,stream=s) for d in cfg["call_deltas"] for s in streams if len(rr:=[r for r in rows if r["delta"]==d and r["stream"]==s])==4 and all(r["passed"] for r in rr)]
    N.dump_csv(OUT/"screen.csv",rows);N.dump_csv(OUT/"paired_trades.csv",details);N.dump_csv(OUT/"skips.csv",skips)
    assert C.sha256(path)==digest
    result=dict(registry_sha256=reg_hash,source_sha256=C.sha256(__file__),input_sha256=digest,conditions=len(rows),paired_rows=len(details),skip_rows=len(skips),passes=sum(r["passed"] for r in rows),eligible_streams=eligible,hashes=cx.check_hashes(),decision="account_followup_required" if eligible else "reject_no_screen_pass")
    C.write_json(OUT/"summary.json",result)
    for r in rows:
        if r["basis"]=="readme" and r["slip"]==0.5:
            print(r["delta"],r["stream"],"mean",round(r["new_mean"],4),"vs",round(r["base_mean"],4),"ratio",round(r["new_reward_risk"],3),"vs",round(r["base_reward_risk"],3),"worst3",round(r["new_worst3"],3),"pass",r["passed"],flush=True)
    print(json.dumps(result,indent=1),flush=True)

if __name__=="__main__":
    main()
