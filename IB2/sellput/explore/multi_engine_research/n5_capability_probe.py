"""Read-only quote-entitlement probe. No raw downloads, purchases, or trading.
Only one known IWM put over a one-minute historical window; respect Theta lock.
"""
from __future__ import annotations
import json
import argparse
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path
import polars as pl

HERE=Path(__file__).resolve().parent
IB2=HERE.parents[2]
sys.path.insert(0,str(IB2/"download"))
import thetadl

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--recent",action="store_true")
    args=parser.parse_args()
    logging.disable(logging.CRITICAL)
    opt=HERE.parent/"opt"
    day=date(2025,2,28);expiry=date(2025,3,3)
    if args.recent:
        latest=(pl.scan_parquet(opt/"_enriched"/"IWM_dte50.parquet")
                .filter((pl.col("right")=="P") & (pl.col("expiration")>pl.col("date")) & (pl.col("bid")>0) & pl.col("delta").is_finite())
                .select("date","expiration").unique().sort(["date","expiration"],descending=[True,False]).head(1).collect())
        day,expiry=latest.row(0)
    q=(pl.scan_parquet(opt/"_enriched"/"IWM_dte50.parquet")
       .filter((pl.col("date")==day)&(pl.col("expiration")==expiry)&(pl.col("right")=="P")&(pl.col("bid")>0)&pl.col("delta").is_finite())
       .with_columns((pl.col("delta")+0.2).abs().alias("distance")).sort("distance","strike").select("strike").head(1).collect())
    assert q.height==1
    strike=float(q["strike"][0])
    result=dict(probed_at_utc=datetime.now(timezone.utc).isoformat(),symbol="IWM",date=str(day),expiration=str(expiry),strike=strike,
                endpoint="option_history_quote",interval="1m",time_window_et=["15:50:00","15:51:00"],purchased=False,raw_files_written=False)
    try:
        with thetadl.SingleSession(thetadl.CACHE):
            client=thetadl.make_client()
            data=client.option_history_quote(symbol="IWM",expiration=expiry,date=day,strike=str(strike),right="put",interval="1m",start_time="15:50:00",end_time="15:51:00")
            result.update(status="AVAILABLE",rows=data.height,columns=data.columns)
    except Exception as exc:
        status=exc.code().name if callable(getattr(exc,"code",None)) else type(exc).__name__
        result.update(status=status,error_class=type(exc).__name__,category=thetadl._kind(exc))
    except SystemExit:
        result.update(status="BUSY_LIVE_SESSION_LOCK")
    path=HERE/"out"/("n5_quote_capability_recent.json" if args.recent else "n5_quote_capability.json")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2),flush=True)

if __name__=="__main__":
    main()
