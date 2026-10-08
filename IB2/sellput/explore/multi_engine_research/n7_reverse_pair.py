"""N7: sell RUTW spread, buy matched IWM puts; actual quotes, joint cash."""
from __future__ import annotations
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import polars as pl
import common as C
import run_research as R
import n2_screen as N
sys.path.insert(0, str(C.OPT))
from bt import Book, COLS, Leg
REG = Path(__file__).with_name("n7_registry.json")
OUT = C.OUT / "n7_reverse_pair"
RUT_FEE = 1.2

def valid(q):
    return q is not None and all(np.isfinite(q[k]) for k in ("bid", "ask", "mid")) and 0 <= q["bid"] <= q["mid"] <= q["ask"] and q["ask"] > 0

def entries(book, day, exp):
    data = book.by_date.get(day)
    if data is None:
        return []
    return [r for r in data.filter((pl.col("expiration")==exp) & (pl.col("right")=="P")).to_dicts() if valid(r)]

def held_path(book, tr, cal, gap):
    exp = tr.legs[0].exp
    dates = [d for d in cal if tr.t0 <= d <= exp]
    assert dates and dates[0]==tr.t0 and dates[-1]==exp
    assert exp in book.settle, ("Missing settlement blocks evaluation", exp)
    series = [book.series(l) for l in tr.legs]
    last = list(tr.info["legs0"])
    fee = book.fee * sum(abs(l.qty) for l in tr.legs)
    prev = tr.cost0 + fee
    changes, stale = [], []
    for d in dates:
        if d==exp:
            s = book.settle[d]
            mark = N.payoff(tr.legs,s) - book.fee*sum(abs(l.qty) for l in tr.legs if l.strike>s)
        else:
            missing = False
            for j,ss in enumerate(series):
                row = ss.get(d)
                if valid(row):
                    last[j] = row
                else:
                    missing = True
            mark = 100*sum(l.qty*q["mid"] for l,q in zip(tr.legs,last))
            if missing:
                assert d!=tr.t0
                stale.append(d)
                if gap=="worst":
                    mark = 0.0 if all(l.qty>0 for l in tr.legs) else -100*(max(l.strike for l in tr.legs)-min(l.strike for l in tr.legs))
        changes.append(mark-prev)
        prev = mark
    pnl = np.asarray(changes)
    expected = N.payoff(tr.legs,book.settle[exp])-tr.cost0-fee-book.fee*sum(abs(l.qty) for l in tr.legs if l.strike>book.settle[exp])
    assert abs(pnl.sum()-expected)<1e-7
    return dates,pnl,fee,stale

@dataclass
class Bundle:
    t0: object
    dates: list
    pnl: np.ndarray
    cost: float
    fee: float
    risk: float
    info: dict

def build(iwm,rut,source,cal,gap="last"):
    exp = source.legs[0].exp
    short = next(l for l in source.legs if l.qty<0)
    wing = next(l for l in source.legs if l.qty>0)
    iq = next((r for r in entries(iwm,source.t0,exp) if r["strike"]==short.strike),None)
    rr = entries(rut,source.t0,exp)
    sellers = [r for r in rr if r["bid"]>0 and np.isfinite(r["F"]) and r["F"]>0]
    if iq is None or not sellers:
        return None,"missing_entry_quote"
    if not np.isfinite(iq["F"]) or iq["F"]<=0:
        return None,"invalid_entry_forward"
    rf = float(np.median([r["F"] for r in sellers]))
    ratio = rf/iq["F"]
    n = math.floor(ratio+0.5)
    if n<1:
        return None,"invalid_integer_ratio"
    rs = min(sellers,key=lambda r:(abs(r["strike"]-short.strike*ratio),r["strike"]))
    buyers = [r for r in rr if r["strike"]<=wing.strike*ratio+1e-9 and r["strike"]<rs["strike"]]
    if not buyers:
        return None,"missing_entry_wing"
    rl = max(buyers,key=lambda r:r["strike"])
    a = rut.open(source.t0,[Leg(exp,"P",rs["strike"],-1),Leg(exp,"P",rl["strike"],1)])
    b = iwm.open(source.t0,[Leg(exp,"P",short.strike,n)],risk="debit")
    if a is None or b is None or a.cost0>=0:
        return None,"invalid_entry_credit_or_risk"
    ad,ap,af,ag = held_path(rut,a,cal,gap)
    bd,bp,bf,bg = held_path(iwm,b,cal,gap)
    assert ad==bd
    risk = N.exact_risk(a.legs,a.cost0,rut.fee)+b.cost0+2*n*iwm.fee
    pnl = ap+bp
    assert risk>0 and pnl.sum()>=-risk-1e-7
    info = dict(stream=source.info["stream"],expiry=exp,rut_short=rs["strike"],rut_long=rl["strike"],iwm_strike=short.strike,iwm_contracts=n,
                rut_forward=rf,iwm_forward=iq["F"],rut_cost=a.cost0,iwm_cost=b.cost0,rut_pnl=float(ap.sum()),iwm_pnl=float(bp.sum()),stale_rut=ag,stale_iwm=bg)
    return Bundle(source.t0,ad,pnl,a.cost0+b.cost0,af+bf,risk,info),None

def account(cal,bundles,capital):
    by = {}
    for b in bundles:
        by.setdefault(b.t0,[]).append(b)
    cash = equity = float(capital)
    active = None
    rows,orders,skipped = [],[],[]
    max_error = 0.0
    for d in cal:
        daypnl = 0.0
        if active is not None:
            b,n,k,cum = active
            assert b.dates[k]==d
            daypnl += n*b.pnl[k]
            cum += b.pnl[k]
            k += 1
            if k==len(b.dates):
                cash += n*(b.cost+b.fee+cum)
                active = None
            else:
                active = (b,n,k,cum)
        for b in by.get(d,[]):
            if active is not None:
                skipped.append(dict(date=d,stream=b.info["stream"],reason="existing_position"))
                continue
            budget = min(equity,cash)
            n = max(0,math.floor(budget/b.risk))
            if not n:
                skipped.append(dict(date=d,stream=b.info["stream"],reason="integer_funding"))
                continue
            assert n*b.risk<=budget+1e-7
            assert b.dates[0]==d and len(b.dates)>1
            cash -= n*(b.cost+b.fee)
            daypnl += n*b.pnl[0]
            active = (b,n,1,b.pnl[0])
            orders.append(dict(entry=d,stream=b.info["stream"],bundles=n,risk=n*b.risk,entry_budget=budget,
                               rut_short=b.info["rut_short"],rut_long=b.info["rut_long"],iwm_contracts=n*b.info["iwm_contracts"]))
        equity += daypnl
        mark = 0.0 if active is None else active[1]*(active[0].cost+active[0].fee+active[3])
        error = abs(cash+mark-equity)
        max_error = max(max_error,error)
        assert error<1e-6*max(1,abs(equity)),(d,error)
        assert cash>=-1e-6 and equity>0,(d,cash,equity)
        rows.append(dict(date=d,equity=equity,cash=cash,position_value=mark,pnl=daypnl,used_risk=0.0 if active is None else active[1]*active[0].risk))
    assert active is None
    return dict(equity=np.asarray([r["equity"] for r in rows]),ledger=rows,orders=orders,skipped=skipped,max_error=max_error)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    cfg = json.loads(REG.read_text(encoding="utf-8"))
    digest = C.sha256(REG)
    freeze = OUT/"freeze.json"
    if freeze.exists():
        assert json.loads(freeze.read_text())["registry_sha256"]==digest
    else:
        C.write_json(freeze,dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(),registry_sha256=digest,source_sha256=C.sha256(__file__)))
    inputs = [C.OUT/"enriched_RUTW.parquet",C.OPT/"_enriched"/"IWM_dte50.parquet",C.YF/"_RUT.parquet",C.OUT/"n6_same_index"/"baseline.csv"]
    hashes = {str(p):C.sha256(p) for p in inputs}
    cx = R.ctx()
    def quotes(p):
        return pl.scan_parquet(p).filter((pl.col("right")=="P") & (pl.col("date")>=C.CAL_START) & (pl.col("date")<=C.CAL_END) & ((pl.col("expiration")-pl.col("date")).dt.total_days()<=5)).select(COLS).collect()
    rq,iq = quotes(inputs[0]),quotes(inputs[1])
    rd = C.daily("^RUT")
    settle = dict(zip(rd["date"].to_list(),rd["close"].to_list()))
    generated = {}
    for slip in cfg["slips"]:
        iwm,rut = Book(iq,cx.spot["IWM"],N.FEE,slip),Book(rq,settle,RUT_FEE,slip)
        for basis in cfg["calendars"]:
            sources = [t for t in cx.trades("B4",basis,slip) if t.info["stream"] in cfg["streams"]]
            assert all(t.exit=="expiry" for t in sources)
            for gap in ("last","worst"):
                good,bad = [],[]
                for source in sources:
                    b,reason = build(iwm,rut,source,cx.cal,gap)
                    if b is None:
                        bad.append(dict(entry=source.t0,stream=source.info["stream"],reason=reason))
                    else:
                        good.append(b)
                generated[basis,slip,gap] = (good,bad)
                print("bundles",basis,slip,gap,len(good),"entry skips",len(bad),flush=True)
    baselines = {(r["tier"],r["basis"],float(r["slip"]),int(r["capital"])):r for r in pl.read_csv(inputs[3]).to_dicts()}
    metrics,ledgers,orders,trade_rows,skips = [],[],[],[],[]
    max_difference = 0.0
    for basis in cfg["calendars"]:
        for slip in cfg["slips"]:
            original = generated[basis,slip,"last"][0]
            stressed = generated[basis,slip,"worst"][0]
            assert len(original)==len(stressed)
            for a,b in zip(original,stressed):
                assert (a.t0,a.cost,a.risk)==(b.t0,b.cost,b.risk)
                max_difference = max(max_difference,abs(a.pnl.sum()-b.pnl.sum()))
            for gap in ("last","worst"):
                bundles,bad = generated[basis,slip,gap]
                skips.extend(dict(basis=basis,slip=slip,gap=gap,**r) for r in bad)
                trade_rows.extend(dict(basis=basis,slip=slip,gap=gap,entry=b.t0,cost=b.cost,fee=b.fee,risk=b.risk,pnl=float(b.pnl.sum()),**b.info) for b in bundles)
                for cap in cfg["capitals"]:
                    got = account(cx.cal,bundles,cap)
                    flags = dict(basis=basis,slip=slip,capital=cap,gap=gap)
                    mm = C.stats(cx.cal,got["equity"])
                    for tier in ("B4","B4X"):
                        bm = baselines[tier,basis,slip,cap]
                        metrics.append(dict(tier=tier,**flags,**mm,dcagr_pp=100*(mm["cagr"]-bm["cagr"]),ddepth_pp=100*(bm["maxdd"]-mm["maxdd"]),
                                            calmar_relative=mm["calmar"]/bm["calmar"]-1,
                                            dual=mm["cagr"]>=bm["cagr"] and mm["maxdd"]>=bm["maxdd"] and (mm["cagr"]>bm["cagr"] or mm["maxdd"]>bm["maxdd"]),
                                            trades=len(got["orders"]),cash_error=got["max_error"]))
                    ledgers.extend(dict(**flags,**r) for r in got["ledger"])
                    orders.extend(dict(**flags,**r) for r in got["orders"])
                    skips.extend(dict(**flags,**r) for r in got["skipped"])
    N.dump_csv(OUT/"metrics.csv",metrics)
    N.dump_csv(OUT/"ledger.csv",ledgers)
    N.dump_csv(OUT/"orders.csv",orders)
    N.dump_csv(OUT/"trades.csv",trade_rows)
    C.write_json(OUT/"skips.json",skips)
    summaries=[]
    for gap in ("last","worst"):
        for tier in ("B4","B4X"):
            rows=[r for r in metrics if r["gap"]==gap and r["tier"]==tier]
            dual=sum(r["dual"] for r in rows)
            calpass=sum(r["calmar_relative"]>=.15 for r in rows)
            summaries.append(dict(gap=gap,tier=tier,n=len(rows),dual=dual,calmar15=calpass,
                                  median_cagr=float(np.median([r["cagr"] for r in rows])),median_dd=float(np.median([r["maxdd"] for r in rows])),
                                  further_checks_required=dual==12 or calpass>=10))
    for p,h in hashes.items():
        assert C.sha256(p)==h,p
    result=dict(registry_sha256=digest,source_sha256=C.sha256(__file__),input_hashes=hashes,summary=summaries,protected=cx.check_hashes(),
                gap_trade_total_max_difference=max_difference,execution_validated=False,
                stale=[dict(basis=basis,slip=slip,entry=b.t0,**b.info) for (basis,slip,gap),(bb,_) in generated.items() if gap=="last" for b in bb if b.info["stale_rut"] or b.info["stale_iwm"]],
                decision="further_checks" if any(r["further_checks_required"] for r in summaries) else "no_candidate")
    C.write_json(OUT/"summary.json",result)
    print(json.dumps(dict(summary=summaries,decision=result["decision"],stale=len(result["stale"])),ensure_ascii=False,indent=1),flush=True)

if __name__=="__main__":
    main()
