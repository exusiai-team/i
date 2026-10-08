"""N4 frozen credit-market information experiment: causal features, offline account tests."""
from __future__ import annotations
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score
import common as C
import run_research as R
import n2_screen as N

REG=Path(__file__).with_name("n4_registry.json")
OUT=C.OUT/"n4_credit"
SYMS=("IWM","SPY","HYG","TLT","XLF","^VIX","^VIX3M")
CONTROL=["log_vix","vix_term","iwm_momentum5"]
EXTRA=["hyg_residual5","hyg_residual20","xlf_residual5"]

def panel():
    out={}
    for s in SYMS:
        d=C.daily(s).to_pandas().set_index("date")
        d.index=pd.DatetimeIndex(d.index)
        out[s]=d
    idx=out["IWM"].index
    adj=pd.DataFrame({s:d["adj"].reindex(idx) for s,d in out.items()})
    close=pd.DataFrame({s:d["close"].reindex(idx) for s,d in out.items()})
    return adj,close

def features(adj,close):
    r=adj.pct_change(fill_method=None)
    rv=r["IWM"].rolling(20).std(ddof=0)
    x=pd.DataFrame(index=adj.index)
    x["log_vix"]=np.log(close["^VIX"])
    x["vix_term"]=close["^VIX"]/close["^VIX3M"]
    x["iwm_momentum5"]=adj["IWM"].pct_change(5,fill_method=None)/(rv*np.sqrt(5))
    for a,b,prefix,horizons in (("HYG","TLT","hyg",(5,20)),("XLF","SPY","xlf",(5,))):
        beta=r[a].rolling(252).cov(r[b])/r[b].rolling(252).var()
        residual=r[a]-beta*r[b]
        vol=residual.rolling(60).std(ddof=0)
        for h in horizons:
            x[prefix+"_residual"+str(h)]=residual.rolling(h).sum()/(vol*np.sqrt(h))
    return x.replace([np.inf,-np.inf],np.nan),rv

def training_set(x,rv,close,h,cutoff,start="2009-01-01"):
    fwd=close["IWM"].shift(-h)/close["IWM"]-1
    maturity=pd.Series(close.index,index=close.index).shift(-h)
    y=(fwd < -1.5*rv*np.sqrt(h)).astype(int)
    mask=(x.index>=pd.Timestamp(start)) & (maturity<=pd.Timestamp(cutoff)) & fwd.notna() & rv.notna() & x.notna().all(axis=1)
    return x.loc[mask],y.loc[mask],y,fwd.notna(),maturity

def fit_predict(x,y,allx):
    mean=x.mean();std=x.std(ddof=0).replace(0,1)
    z=((x-mean)/std).clip(-5,5)
    model=LogisticRegression(C=1.0,max_iter=2000,solver="lbfgs")
    model.fit(z.to_numpy(),y.to_numpy())
    prob=pd.Series(np.nan,index=allx.index)
    valid=allx.notna().all(axis=1)
    prob.loc[valid]=model.predict_proba(((allx.loc[valid]-mean)/std).clip(-5,5).to_numpy())[:,1]
    info=dict(train_n=len(y),train_rate=float(y.mean()),train_first=str(x.index[0].date()),train_last=str(x.index[-1].date()),
              columns=list(x.columns),mean=mean.to_dict(),std=std.to_dict(),coef=model.coef_[0].tolist(),intercept=float(model.intercept_[0]))
    return prob,info

def predict_all(adj,close):
    x,rv=features(adj,close)
    predictions,models,validation={},[],[]
    for h in (1,2):
        xx,yy,y,known,maturity=training_set(x,rv,close,h,"2023-05-31")
        for name,cols in (("control",CONTROL),("credit",CONTROL+EXTRA)):
            prob,model=fit_predict(xx[cols],yy,x[cols])
            model.update(model=name,horizon=h,maturity_end=str(maturity.loc[xx.index].max().date()))
            predictions[(name,h)]=(prob,model["train_rate"])
            models.append(model)
            vx,vy,_,_,_=training_set(x,rv,close,h,"2015-12-31")
            vp,vm=fit_predict(vx[cols],vy,x[cols])
            valid=(x.index>=pd.Timestamp("2016-01-01")) & (maturity<=pd.Timestamp("2022-12-31")) & known & vp.notna() & x.notna().all(axis=1)
            yv,pv=y.loc[valid],vp.loc[valid]
            validation.append(dict(model=name,horizon=h,n=len(yv),events=int(yv.sum()),auc=float(roc_auc_score(yv,pv)),
                logloss=float(log_loss(yv,pv)),constant_logloss=float(log_loss(yv,np.repeat(vm["train_rate"],len(yv)))),
                brier=float(np.mean((yv-pv)**2)),flag_rate=float((pv>=2*vm["train_rate"]).mean())))
    return predictions,models,validation

def causal_check(adj,close,predictions,models):
    x,rv=features(adj,close)
    cutoff=pd.Timestamp("2024-12-31")
    aa,cc=adj.copy(),close.copy()
    for j,s in enumerate(aa):
        mask=aa.index>cutoff
        factor=np.linspace(0.5,2.0+0.1*j,int(mask.sum()))
        aa.loc[mask,s]*=factor;cc.loc[mask,s]*=factor
    xx,_=features(aa,cc)
    np.testing.assert_allclose(x.loc[:cutoff].to_numpy(),xx.loc[:cutoff].to_numpy(),equal_nan=True,rtol=0,atol=0)
    tx,tr=features(aa,cc)
    for h in (1,2):
        px,py,*_=training_set(tx,tr,cc,h,"2023-05-31")
        for name,cols in (("control",CONTROL),("credit",CONTROL+EXTRA)):
            pp,info=fit_predict(px[cols],py,tx[cols])
            np.testing.assert_allclose(predictions[(name,h)][0].loc[:cutoff].to_numpy(),pp.loc[:cutoff].to_numpy(),equal_nan=True,rtol=0,atol=1e-14)
    assert all(m["maturity_end"]<="2023-05-31" for m in models)
    return dict(future_perturbation="PASS",training_label_maturity="PASS",feature_cutoff=str(cutoff.date()))

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    digest=C.sha256(REG)
    freeze=OUT/"freeze.json"
    if freeze.exists():
        assert json.loads(freeze.read_text(encoding="utf-8"))["registry_sha256"]==digest
    else:
        C.write_json(freeze,dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(),registry_sha256=digest,source_sha256=C.sha256(__file__)))
    inputs={str(C.YF/(s.replace("^","_")+".parquet")):C.sha256(C.YF/(s.replace("^","_")+".parquet")) for s in SYMS}
    adj,close=panel()
    predictions,models,validation=predict_all(adj,close)
    checks=causal_check(adj,close,predictions,models)
    C.write_json(OUT/"models.json",models)
    C.write_json(OUT/"validation.json",validation)
    print("N4 validation",json.dumps(validation),flush=True)
    cx=R.ctx()
    import accounting as ac
    import gate_lib as gl
    rows,curves,decisions=[],[],[]
    for tier,basis,slip,capital in cx.conditions():
        baseline=cx.run(tier,basis,slip,capital)
        bm=C.stats(cx.cal,baseline["eq"]["equity"].to_numpy())
        for model in ("control","credit"):
            trades=[];flagged=missing=0
            for s in cx.trades(tier,basis,slip):
                t=copy.copy(s);t.info=dict(s.info)
                if cx.sym[s.info["stream"]]=="IWM":
                    horizon=cx.S.STREAMS[s.info["stream"]].h
                    probs,rate=predictions[(model,horizon)]
                    p=probs.get(pd.Timestamp(s.t0),np.nan)
                    if not np.isfinite(p):
                        missing+=1
                        factor=1.0
                    else:
                        factor=0.5 if p>=2*rate else 1.0
                    flagged+=factor<1
                    t.info["w"]*=factor
                    if capital==25000 and slip==0.5:
                        decisions.append(dict(tier=tier,basis=basis,model=model,entry=s.t0,stream=s.info["stream"],probability=p,threshold=2*rate,multiplier=factor))
                trades.append(t)
            assert missing==0,(tier,basis,model,missing)
            sim=ac.simulate(trades,cx.cal,gl.RISK_FRAC,capital,cx.spot,cx.sym,cx.S.tail_scen(tier),cx.S.TAIL_CAP[tier])
            reconciliation=ac.reconcile(sim,capital)
            eq=sim["eq"]["equity"].to_numpy()
            mm=C.stats(cx.cal,eq)
            rows.append(dict(tier=tier,basis=basis,slip=slip,capital=capital,model=model,flagged_trades=flagged,filled=len(sim["done"]),reconciliation_error=reconciliation,equity_max_diff=float(np.max(np.abs(eq-baseline["eq"]["equity"].to_numpy()))),
                cagr=mm["cagr"],maxdd=mm["maxdd"],calmar=mm["calmar"],base_cagr=bm["cagr"],base_maxdd=bm["maxdd"],base_calmar=bm["calmar"],
                dcagr_pp=100*(mm["cagr"]-bm["cagr"]),ddepth_pp=100*(bm["maxdd"]-mm["maxdd"]),calmar_relative=mm["calmar"]/bm["calmar"]-1,
                dual=mm["cagr"]>=bm["cagr"] and mm["maxdd"]>=bm["maxdd"],worst_d=mm["worst_d"],es975=mm["es975_d"]))
            curves.extend(dict(tier=tier,basis=basis,slip=slip,capital=capital,model=model,date=d,equity=float(v)) for d,v in zip(cx.cal,eq))
    N.dump_csv(OUT/"metrics.csv",rows);N.dump_csv(OUT/"equity.csv",curves);N.dump_csv(OUT/"decisions.csv",decisions)
    summary=[]
    for tier in ("B4","B4X"):
        for model in ("control","credit"):
            rr=[r for r in rows if r["tier"]==tier and r["model"]==model]
            dual=sum(r["dual"] for r in rr)
            calpass=sum(r["calmar_relative"]>=0.15 for r in rr)
            unchanged=all(r["equity_max_diff"]==0 for r in rr)
            summary.append(dict(tier=tier,model=model,n=len(rr),dual_including_equal=dual,calmar15=calpass,unchanged=unchanged,flagged_trades=max(r["flagged_trades"] for r in rr),median_dcagr_pp=float(np.median([r["dcagr_pp"] for r in rr])),
                median_ddepth_pp=float(np.median([r["ddepth_pp"] for r in rr])),median_calmar_relative=float(np.median([r["calmar_relative"] for r in rr])),candidate=(dual==12 or calpass>=10) and not unchanged))
    for name,h in inputs.items():
        assert C.sha256(name)==h,name
    result=dict(registry_sha256=digest,source_sha256=C.sha256(__file__),input_hashes=inputs,conditions=len(rows),checks=checks,hashes=cx.check_hashes(),summary=summary,
        decision="further_risk_checks_required" if any(r["candidate"] for r in summary) else "no_candidate_no_threshold_retuning")
    C.write_json(OUT/"summary.json",result)
    print(json.dumps(result,ensure_ascii=False,indent=1),flush=True)

if __name__=="__main__":
    main()
