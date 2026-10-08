"""N2 frozen put-backspread screen. Real local quotes, paired dates, no download."""
from __future__ import annotations
import copy
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import polars as pl
import common as C
import run_research as R

REG = Path(__file__).with_name("n2_registry.json")
OUT = C.OUT / "n2_backspread"
FEE = 0.65

def payoff(legs, spot):
    return 100.0 * sum(l.qty * max(l.strike - spot, 0.0) for l in legs)

def baseline_with_expiry_fees(source, spot):
    """Cached expiry trades have entry fees only. Align both research sides."""
    tr=copy.copy(source)
    tr.pnl=source.pnl.copy()
    entry_fee=FEE*sum(abs(l.qty) for l in tr.legs)
    expected=payoff(tr.legs,spot)-tr.cost0-entry_fee
    assert tr.exit=="expiry" and abs(source.total-expected)<1e-7,(source.t0,source.total,expected)
    tr.pnl[-1]-=FEE*sum(abs(l.qty) for l in tr.legs if l.strike>spot)
    return tr

def exact_risk(legs, cost, fee=FEE):
    """Expiry worst loss incl. entry fee and ITM exit discontinuities."""
    knots = sorted({0.0, *(l.strike for l in legs)})
    points = knots + [max(0.0, np.nextafter(k, -np.inf)) for k in knots if k > 0]
    entry_fee = fee * sum(abs(l.qty) for l in legs)
    return max(cost + entry_fee + fee * sum(abs(l.qty) for l in legs if l.strike > s) - payoff(legs, s) for s in points)

def candidate(book, source, deltas):
    from bt import Leg
    day, exp = source.t0, source.legs[0].exp
    chain = book.chain(day, exp, "P").filter(pl.col("delta").is_finite() & pl.col("F").is_finite() & (pl.col("ask") >= pl.col("bid")))
    if chain.is_empty():
        return None, "missing_chain"
    rows = chain.to_dicts()
    high, low = [min(rows, key=lambda r: (abs(r["delta"] + d), r["strike"])) for d in deltas]
    if high["strike"] <= low["strike"]:
        return None, "collapsed_strikes"
    legs = [Leg(exp, "P", high["strike"], -1), Leg(exp, "P", low["strike"], 2)]
    tr = book.open(day, legs)
    if tr is None:
        return None, "invalid_risk"
    required = [d for d in source.dates if day <= d < exp]
    if exp not in book.settle:
        return None, "missing_settlement"
    for leg in legs:
        series = book.series(leg)
        for d in required:
            q = series.get(d)
            if q is None or not all(np.isfinite(q[k]) for k in ("bid", "ask", "mid")) or q["bid"] < 0 or q["ask"] < q["bid"]:
                return None, "missing_or_invalid_held_quote"
    tr = book.realize(tr, book.path(tr))
    if tr.exit != "expiry" or tr.dates != source.dates:
        return None, "calendar_mismatch"
    spot = book.settle[exp]
    tr.pnl[-1] -= FEE * sum(abs(l.qty) for l in legs if l.strike > spot)
    tr.risk = exact_risk(legs, tr.cost0)
    tr.info = dict(source.info, legs0=tr.info["legs0"], delta_short=high["delta"], delta_long=low["delta"])
    expected = payoff(legs, spot)-tr.cost0-FEE*sum(abs(l.qty) for l in legs)-FEE*sum(abs(l.qty) for l in legs if l.strike > spot)
    assert abs(tr.total-expected) < 1e-8, (tr.t0,tr.total,expected)
    assert tr.total >= -tr.risk-1e-8
    return tr, None

def describe(values):
    a = np.asarray(values, dtype=float)
    sd = float(a.std())
    return dict(n=len(a), mean=float(a.mean()), std=sd, reward_risk=float(a.mean()/sd) if sd else None, worst=float(a.min()), worst3=float(np.sort(a)[:3].mean()), win_rate=float((a > 0).mean()))

def dump_csv(path, rows):
    if rows:
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

def main():
    cfg = json.loads(REG.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    reg_hash = C.sha256(REG)
    freeze = OUT / "freeze.json"
    if freeze.exists():
        assert json.loads(freeze.read_text(encoding="utf-8"))["registry_sha256"] == reg_hash
    else:
        C.write_json(freeze, dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(), registry_sha256=reg_hash, source_sha256=C.sha256(__file__), results_existed=False))
    cx = R.ctx()
    sys.path.insert(0, str(C.OPT))
    from bt import Book, COLS
    quote_path = C.OPT / "_enriched" / "IWM_dte50.parquet"
    q = (pl.scan_parquet(quote_path).filter((pl.col("right") == "P") & (pl.col("date") >= C.CAL_START) & (pl.col("date") <= C.CAL_END) & ((pl.col("expiration")-pl.col("date")).dt.total_days() <= 5)).select(COLS).collect())
    inputs = {str(quote_path): C.sha256(quote_path), str(C.YF/"IWM.parquet"): C.sha256(C.YF/"IWM.parquet")}
    print("N2 quotes",q.height,"registry",reg_hash,flush=True)
    summaries, details, skips, generated = [], [], [], {}
    for slip in cfg["slips"]:
        book = Book(q,cx.spot["IWM"],fee=FEE,slip=slip)
        for basis in ("readme","patched"):
            sources = [t for t in cx.trades("B4",basis,slip) if t.info["stream"] in cfg["target_streams"] and t.exit == "expiry" and t.dates[-1] <= C.CAL_END]
            for name,deltas in cfg["candidates"].items():
                paired = []
                for cached_source in sources:
                    source=baseline_with_expiry_fees(cached_source,book.settle[cached_source.dates[-1]])
                    key = (slip,source.t0,source.legs[0].exp,name)
                    if key not in generated:
                        generated[key] = candidate(book,source,deltas)
                    tr,reason = generated[key]
                    if tr is None:
                        skips.append(dict(slip=slip,basis=basis,candidate=name,stream=source.info["stream"],date=source.t0,reason=reason))
                        continue
                    base_risk = exact_risk(source.legs,source.cost0)
                    paired.append((source,tr,base_risk))
                    details.append(dict(slip=slip,basis=basis,candidate=name,stream=source.info["stream"],entry=tr.t0,expiry=tr.dates[-1],short_strike=tr.legs[0].strike,long_strike=tr.legs[1].strike,short_delta=tr.info["delta_short"],long_delta=tr.info["delta_long"],cost=tr.cost0,risk=tr.risk,pnl=tr.total,base_risk=base_risk,base_pnl=source.total,relative_pnl=tr.total/tr.risk-source.total/base_risk))
                for stream in cfg["target_streams"]:
                    pairs=[(s,t,r) for s,t,r in paired if s.info["stream"] == stream]
                    if not pairs:
                        continue
                    a=describe([t.total/t.risk for s,t,r in pairs])
                    b=describe([s.total/r for s,t,r in pairs])
                    coverage=len(pairs)/sum(s.info["stream"] == stream for s in sources)
                    passed=coverage>=0.95 and a["mean"]>=b["mean"] and a["reward_risk"]>=b["reward_risk"] and a["worst3"]>=b["worst3"]
                    summaries.append(dict(slip=slip,basis=basis,candidate=name,stream=stream,coverage=coverage,passed=passed,**{"new_"+k:v for k,v in a.items()},**{"base_"+k:v for k,v in b.items()}))
        del book
    dump_csv(OUT/"paired_trades.csv",details)
    dump_csv(OUT/"screen.csv",summaries)
    dump_csv(OUT/"skips.csv",skips)
    eligible=[]
    for name in cfg["candidates"]:
        for stream in cfg["target_streams"]:
            rows=[r for r in summaries if r["candidate"] == name and r["stream"] == stream]
            if len(rows)==4 and all(r["passed"] for r in rows):
                eligible.append(dict(candidate=name,stream=stream))
    hashes=cx.check_hashes()
    for name,h in inputs.items():
        assert C.sha256(name)==h,name
    result=dict(registry_sha256=reg_hash,source_sha256=C.sha256(__file__),input_hashes=inputs,conditions=len(summaries),paired_rows=len(details),skip_rows=len(skips),passes=sum(r["passed"] for r in summaries),eligible_streams=eligible,hashes=hashes,decision="account_followup_required" if eligible else "reject_family_no_registered_screen_pass",limitations=["Researched history, not independent OOS","EOD quotes are not executable synchronized close quotes","Expiry loss bound is not actual broker margin or assignment simulation"])
    C.write_json(OUT/"summary.json",result)
    for r in summaries:
        if r["basis"]=="readme" and r["slip"]==0.5:
            print(r["candidate"],r["stream"],"n",r["new_n"],"mean",round(r["new_mean"],4),"vs",round(r["base_mean"],4),"ratio",round(r["new_reward_risk"],3),"vs",round(r["base_reward_risk"],3),"worst3",round(r["new_worst3"],3),"pass",r["passed"],flush=True)
    print(json.dumps(result,ensure_ascii=False,indent=1),flush=True)

if __name__ == "__main__":
    main()
