"""N6: IWM short put spreads + fully paid RUTW puts, conservative integer account."""
from __future__ import annotations
import csv
import json
import math
import pickle
import sys
from datetime import datetime,timezone
from pathlib import Path
import numpy as np
import polars as pl
import common as C
import run_research as R
import n2_screen as N

HERE=Path(__file__).resolve().parent
OUT=C.OUT/"n6_same_index"
REG=HERE/"n6_registry.json"
RUT_FEE=1.2

def make_hedge(book,source,iwm_f,cal,gap_mark="last"):
    from bt import Leg
    t,e=source.t0,source.legs[0].exp
    chain=book.chain(t,e,"P")
    if chain is None:
        return None,"missing_chain"
    chain=chain.filter(pl.col("F").is_finite() & (pl.col("ask")>=pl.col("bid")))
    if chain.is_empty() or not np.isfinite(iwm_f) or iwm_f<=0:
        return None,"missing_forward"
    rut_f=float(chain["F"].median())
    target=source.legs[0].strike*rut_f/iwm_f
    pick=min(chain.to_dicts(),key=lambda r:(abs(r["strike"]-target),r["strike"]))
    leg=Leg(e,"P",pick["strike"],1)
    tr=book.open(t,[leg],risk="debit")
    if tr is None:
        return None,"invalid_trade"
    series=book.series(leg)
    # Future quote availability cannot decide whether the entry happens.
    # Carry the last observed mark, explicitly flag it, and separately stress it at zero.
    dates=[];increments=[];stale=[];last=float(pick["mid"])*100;prev=0.0
    for d in source.dates:
        if d>=e:
            break
        q=series.get(d)
        valid=q is not None and all(np.isfinite(q[k]) for k in ("mid","bid","ask")) and q["bid"]>=0 and q["ask"]>=q["bid"]
        if valid:
            last=float(q["mid"])*100
            mark=last
        else:
            stale.append(d)
            mark=last if gap_mark=="last" else 0.0
        increments.append(mark-tr.cost0-RUT_FEE if d==t else mark-prev)
        dates.append(d);prev=mark
    spot=book.settle[e]
    increments.append(100*max(leg.strike-spot,0)-RUT_FEE*(leg.strike>spot)-prev)
    dates.append(e)
    tr.dates=dates;tr.pnl=np.asarray(increments);tr.exit="expiry"
    tr.risk=tr.cost0+2*RUT_FEE
    tr.info=dict(stream=source.info["stream"],sym="RUTW",iwm_forward=iwm_f,rut_forward=rut_f,target_strike=target,selected_strike=leg.strike,stale_days=stale,gap_mark=gap_mark)
    assert abs(tr.total-(100*max(leg.strike-spot,0)-tr.cost0-RUT_FEE-RUT_FEE*(leg.strike>spot)))<1e-7
    return tr,None

def prepare(cx,slip,gap_mark="last"):
    from bt import Book,COLS
    path=C.OUT/"enriched_RUTW.parquet"
    q=pl.scan_parquet(path).filter((pl.col("right")=="P") & ((pl.col("expiration")-pl.col("date")).dt.total_days()<=5)).select(COLS).collect()
    rut=C.daily("^RUT")
    settle=dict(zip(rut["date"].to_list(),rut["close"].to_list()))
    book=Book(q,settle,fee=RUT_FEE,slip=slip)
    f=(pl.scan_parquet(C.OPT/"_enriched"/"IWM_dte50.parquet")
       .filter((pl.col("right")=="P") & ((pl.col("expiration")-pl.col("date")).dt.total_days()<=5))
       .group_by("date","expiration").agg(pl.col("F").median()).collect())
    fs={(d,e):v for d,e,v in f.iter_rows()}
    pool={};fail=[]
    for basis in ("readme","patched"):
        for source in cx.trades("B4",basis,slip):
            if not source.info["stream"].startswith("iwm"):
                continue
            key=(source.t0,source.legs[0].exp,source.legs[0].strike)
            if key in pool:
                continue
            tr,reason=make_hedge(book,source,fs.get(key[:2],np.nan),cx.cal,gap_mark)
            pool[key]=tr
            if tr is None:
                fail.append(dict(entry=key[0],expiry=key[1],strike=key[2],reason=reason))
    return pool,fail

class Position:
    def __init__(self,tr,units,sym,fee):
        self.tr,self.u,self.sym=tr,units,sym
        self.fee=fee*sum(abs(l.qty) for l in tr.legs)
        self.k=0;self.cum=0.0
    def value(self):
        return self.u*(self.tr.cost0+self.fee+self.cum)

def units_with_hedge(max_short,h,hedge,short_risk,budget):
    n=int(max_short)
    while n>0:
        nh=0 if hedge is None or h==0 else int(math.floor(h*n*hedge.info["iwm_forward"]/hedge.info["rut_forward"]+0.5))
        used=n*short_risk+nh*(hedge.risk if hedge is not None else 0.0)
        if used<=budget+1e-8:
            return n,nh
        n-=1
    return 0,0

def simulate(cx,trades,pool,tier,capital,h):
    import gate_lib as gl
    import tail
    by={}
    for tr in trades:
        by.setdefault(tr.t0,[]).append(tr)
    equity=cash=float(capital)
    positions=[];eq=[];ledger=[];orders=[];done=[];max_error=0.0;missing=0
    caps=cx.S.TAIL_CAP[tier];scen=cx.S.tail_scen(tier)
    for d in cx.cal:
        pnl=0.0;keep=[]
        for p in positions:
            while p.k<len(p.tr.dates) and p.tr.dates[p.k]<=d:
                v=p.tr.pnl[p.k];pnl+=p.u*v;p.cum+=v;p.k+=1
            if p.k<len(p.tr.dates) or p.tr.exit=="open":
                keep.append(p)
            else:
                cash+=p.value()
        positions=keep
        used=sum(p.u*p.tr.risk for p in positions)
        daycaps=caps.get(d.weekday())
        shocks=book=None
        if daycaps is not None and by.get(d):
            shocks=tail.shocked({s:cx.spot[s][d] for s in ("IWM","SPY")},scen)
            book=[sum(p.u*tail.unit_payoff([(l.strike,l.qty) for l in p.tr.legs],shock[p.sym]) for p in positions if p.sym!="RUTW") for shock in shocks]
        for tr in by.get(d,[]):
            sym=cx.sym[tr.info["stream"]]
            target=gl.RISK_FRAC*tr.info.get("w",1.0)*equity
            room=equity-used
            n=math.floor(min(target,room)/tr.risk)
            pay=None
            if shocks is not None:
                pay=[tail.unit_payoff([(l.strike,l.qty) for l in tr.legs],shock[sym]) for shock in shocks]
                n=int(tail.cap_units(n,pay,book,daycaps,equity))
            hedge=pool.get((tr.t0,tr.legs[0].exp,tr.legs[0].strike)) if sym=="IWM" and h>0 else None
            missing+=sym=="IWM" and h>0 and hedge is None
            n,nh=units_with_hedge(n,h,hedge,tr.risk,min(target,room))
            if n<=0:
                continue
            if shocks is not None:
                book=[a+n*b for a,b in zip(book,pay)]
            orders.append(dict(entry=d,stream=tr.info["stream"],short_units=n,hedge_units=nh,hedge_available=hedge is not None,
                protection_fraction=nh*hedge.info["rut_forward"]/(n*hedge.info["iwm_forward"]) if hedge is not None else 0.0))
            for item,quantity,symbol,fee in ((tr,n,sym,N.FEE),(hedge,nh,"RUTW",RUT_FEE)):
                if quantity<=0:
                    continue
                p=Position(item,quantity,symbol,fee)
                cash-=quantity*(item.cost0+p.fee)
                pnl+=quantity*item.pnl[0];p.cum=item.pnl[0];p.k=1
                used+=quantity*item.risk
                done.append((item,quantity,symbol))
                if len(item.dates)>1 or item.exit=="open":
                    positions.append(p)
                else:
                    cash+=p.value()
            assert used<=equity+1e-6,(d,used,equity)
        equity+=pnl
        value=sum(p.value() for p in positions)
        error=abs(cash+value-equity)
        max_error=max(max_error,error)
        assert error<1e-6*max(1,abs(equity)),(d,error)
        assert cash>=-1e-6,(d,cash)
        eq.append(equity)
        ledger.append(dict(date=d,equity=equity,cash=cash,position_value=value,pnl=pnl,used_risk=sum(p.u*p.tr.risk for p in positions)))
    return dict(equity=np.asarray(eq),orders=orders,ledger=ledger,max_error=max_error,done=done,missing=missing)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    cfg=json.loads(REG.read_text(encoding="utf-8"));digest=C.sha256(REG)
    freeze=OUT/"freeze.json"
    if freeze.exists():
        assert json.loads(freeze.read_text())["registry_sha256"]==digest
    else:
        C.write_json(freeze,dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(),registry_sha256=digest,source_sha256=C.sha256(__file__)))
    inputs=[C.OUT/"enriched_RUTW.parquet",C.OPT/"_enriched"/"IWM_dte50.parquet",C.YF/"_RUT.parquet"]
    hashes={str(p):C.sha256(p) for p in inputs}
    cx=R.ctx()
    import accounting as ac
    import gate_lib as gl
    pools={};failures={};stale={}
    for slip in (0.5,1.0):
        pools[slip],failures[slip]=prepare(cx,slip)
        stale[slip]=[dict(entry=t.t0,expiry=t.dates[-1],strike=t.legs[0].strike,dates=t.info["stale_days"]) for t in pools[slip].values() if t is not None and t.info["stale_days"]]
        print("hedge pool",slip,len(pools[slip]),"missing",len(failures[slip]),flush=True)
    metrics=[];orders=[];curves=[];bases=[];baseline_diff=0.0
    for tier,basis,slip,cap in cx.conditions():
        trades=[]
        for t in cx.trades(tier,basis,slip):
            sym=cx.sym[t.info["stream"]]
            trades.append(N.baseline_with_expiry_fees(t,cx.spot[sym][t.dates[-1]]) if t.exit=="expiry" else t)
        original=ac.simulate(trades,cx.cal,gl.RISK_FRAC,cap,cx.spot,cx.sym,cx.S.tail_scen(tier),cx.S.TAIL_CAP[tier])
        zero=simulate(cx,trades,{},tier,cap,0.0)
        error=float(np.max(np.abs(zero["equity"]-original["eq"]["equity"].to_numpy())))
        assert error==0.0,(tier,basis,slip,cap,error)
        baseline_diff=max(baseline_diff,error)
        bm=C.stats(cx.cal,zero["equity"])
        bases.append(dict(tier=tier,basis=basis,slip=slip,capital=cap,**bm))
        for h in cfg["hedge_ratios"]:
            got=simulate(cx,trades,pools[slip],tier,cap,h)
            mm=C.stats(cx.cal,got["equity"])
            flags=dict(tier=tier,basis=basis,slip=slip,capital=cap,hedge_ratio=h)
            hedged=sum(o["hedge_units"]>0 for o in got["orders"])
            metrics.append(dict(**flags,**mm,dcagr_pp=100*(mm["cagr"]-bm["cagr"]),ddepth_pp=100*(bm["maxdd"]-mm["maxdd"]),
                calmar_relative=mm["calmar"]/bm["calmar"]-1,dual=mm["cagr"]>=bm["cagr"] and mm["maxdd"]>=bm["maxdd"] and (mm["cagr"]>bm["cagr"] or mm["maxdd"]>bm["maxdd"]),
                hedged_trades=hedged,hedge_contracts=sum(o["hedge_units"] for o in got["orders"]),unavailable=got["missing"],cash_reconciliation_error=got["max_error"]))
            orders.extend(dict(**flags,**o) for o in got["orders"])
            curves.extend(dict(**flags,**r) for r in got["ledger"])
    N.dump_csv(OUT/"metrics.csv",metrics);N.dump_csv(OUT/"baseline.csv",bases);N.dump_csv(OUT/"orders.csv",orders);N.dump_csv(OUT/"ledger.csv",curves)
    summary=[]
    for tier in ("B4","B4X"):
        for h in cfg["hedge_ratios"]:
            rr=[r for r in metrics if r["tier"]==tier and r["hedge_ratio"]==h]
            dual=sum(r["dual"] for r in rr);calpass=sum(r["calmar_relative"]>=0.15 for r in rr)
            summary.append(dict(tier=tier,hedge_ratio=h,n=len(rr),dual=dual,calmar15=calpass,
                median_dcagr_pp=float(np.median([r["dcagr_pp"] for r in rr])),median_ddepth_pp=float(np.median([r["ddepth_pp"] for r in rr])),
                median_calmar_relative=float(np.median([r["calmar_relative"] for r in rr])),further_checks_required=dual==12 or calpass>=10))
    for p,h in hashes.items():
        assert C.sha256(p)==h,p
    result=dict(registry_sha256=digest,source_sha256=C.sha256(__file__),input_hashes=hashes,conditions=len(metrics),baseline_zero_hedge_max_diff=baseline_diff,failures=failures,stale_quote_contracts=stale,execution_validated=False,
                protected=cx.check_hashes(),summary=summary,decision="further_checks" if any(r["further_checks_required"] for r in summary) else "no_candidate")
    C.write_json(OUT/"summary.json",result)
    print(json.dumps(result,indent=1,default=str),flush=True)

if __name__=="__main__":
    main()
