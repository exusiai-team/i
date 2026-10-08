"""Build a purposive execution-audit pilot; not a performance-selected strategy test."""
from __future__ import annotations
from datetime import date,datetime,timezone
import common as C
import run_research as R
import n2_screen as N

ANCHORS={
    date(2023,8,14):"drawdown_window",date(2023,8,7):"preceding_same_weekday",
    date(2024,11,11):"drawdown_window",date(2024,11,4):"preceding_same_weekday",
    date(2025,2,28):"drawdown_window",date(2025,2,21):"preceding_same_weekday",
}

def main():
    cx=R.ctx()
    actual=cx.run("B4","readme",0.5,25000)
    requests={};trades=[]
    for tr,units in actual["done"]:
        if tr.t0 not in ANCHORS:
            continue
        stream=tr.info["stream"];sym=cx.sym[stream]
        trades.append(dict(entry=tr.t0,group=ANCHORS[tr.t0],stream=stream,units=units,expiry=tr.legs[0].exp))
        for leg in tr.legs:
            for day in cx.cal:
                if not tr.t0<=day<=leg.exp:
                    continue
                key=(sym,leg.exp,leg.strike,leg.right,day)
                row=requests.setdefault(key,dict(symbol=sym,expiration=leg.exp,strike=leg.strike,right=leg.right,date=day,entry=tr.t0,group=ANCHORS[tr.t0],
                    interval="1m",start_time_et="09:30:00",end_time_et="16:00:00",purpose="Quote-price and execution-timing audit; not OOS performance"))
                row["entry"]=min(row["entry"],tr.t0)
    rows=sorted(requests.values(),key=lambda r:(r["date"],r["symbol"],r["expiration"],r["strike"]))
    out=C.OUT/"n5_execution_pilot";out.mkdir(parents=True,exist_ok=True)
    N.dump_csv(out/"contract_days.csv",rows);N.dump_csv(out/"selected_trades.csv",trades)
    requirements=dict(created_at_utc=datetime.now(timezone.utc).isoformat(),baseline="B4 original readme/slip0.5/$25k cached filled contracts, for audit selection only",
        purpose="Determine whether EOD premiums and intraday exits are observable at executable quote sides. The six purposive dates cannot establish strategy superiority.",
        anchor_dates={str(d):v for d,v in ANCHORS.items()},filled_trades=len(trades),contract_days=len(rows),
        unique_contracts=len({(r["symbol"],r["expiration"],r["strike"],r["right"]) for r in rows}),
        dates=sorted({str(r["date"]) for r in rows}),symbols=sorted({r["symbol"] for r in rows}),
        phase1="Known-contract price audit, including all held days until expiry even if original trade took profit earlier. Full-minute quotes 09:30-16:00 ET; at least decision 15:45 and following executable quotes at 15:46,15:50,15:51,15:55,15:56.",
        phase2="A causal entry/exit backtest additionally needs the full put chain at decision time for target expirations, synchronized underlying and VIX/VIX3M. Do not choose strikes with same-day EOD information then call earlier fills executable.",
        required_option_fields=["symbol","expiration","strike","right","quote timestamp and timezone","bid","ask","bid size","ask size","quote condition","last quote update time or explicit stale flag"],
        underlying_and_index_fields=["IWM/SPY timestamped bid and ask","VIX/VIX3M observations available at decision time"],
        costs="Use observed bid/ask plus recorded contract commissions; no midpoint fills; both comparison strategies use identical timing and costs.",
        rejection="Missing/invalid quote is no fill, not a zero-price free option. Data gaps do not authorize deleting already-open losses.",
        current_access="ThetaData one-contract one-minute request returned PERMISSION_DENIED; see ../n5_quote_capability.json",
        order_routing="No live trading and no paid data purchase authorized or performed by this manifest.",hashes=cx.check_hashes())
    C.write_json(out/"requirements.json",requirements)
    print({k:requirements[k] for k in ["filled_trades","contract_days","unique_contracts","dates","symbols"]})

if __name__=="__main__":
    main()
