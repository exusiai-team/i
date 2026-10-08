"""N6 missing-long-mark sensitivity. Diagnostic, not a new trading candidate."""
import csv
import json
import n6_same_index as H

def main():
    cx=H.R.ctx()
    pools={s:H.prepare(cx,s,gap_mark="zero")[0] for s in (0.5,1.0)}
    ref={(r["tier"],r["basis"],float(r["slip"]),int(r["capital"]),float(r["hedge_ratio"])):r for r in csv.DictReader((H.OUT/"metrics.csv").open())}
    base={(r["tier"],r["basis"],float(r["slip"]),int(r["capital"])):r for r in csv.DictReader((H.OUT/"baseline.csv").open())}
    rows=[]
    for tier,basis,slip,cap in cx.conditions():
        trades=[H.N.baseline_with_expiry_fees(t,cx.spot[cx.sym[t.info["stream"]]][t.dates[-1]]) if t.exit=="expiry" else t for t in cx.trades(tier,basis,slip)]
        for h in (0.5,1.0):
            got=H.simulate(cx,trades,pools[slip],tier,cap,h)
            m=H.C.stats(cx.cal,got["equity"])
            r=ref[(tier,basis,slip,cap,h)];b=base[(tier,basis,slip,cap)]
            rows.append(dict(tier=tier,basis=basis,slip=slip,capital=cap,hedge_ratio=h,**m,
                cagr_change_vs_last=100*(m["cagr"]-float(r["cagr"])),dd_change_vs_last=100*(m["maxdd"]-float(r["maxdd"])),
                calmar_relative=m["calmar"]/float(b["calmar"])-1,dual=m["cagr"]>=float(b["cagr"]) and m["maxdd"]>=float(b["maxdd"])))
    H.N.dump_csv(H.OUT/"zero_gap_metrics.csv",rows)
    result=dict(conditions=len(rows),dual=sum(r["dual"] for r in rows),calmar15=sum(r["calmar_relative"]>=.15 for r in rows),
                max_abs_cagr_change_pp=max(abs(r["cagr_change_vs_last"]) for r in rows),max_abs_dd_change_pp=max(abs(r["dd_change_vs_last"]) for r in rows),hashes=cx.check_hashes())
    H.C.write_json(H.OUT/"gap_sensitivity.json",result)
    print(json.dumps(result,indent=1))

if __name__=="__main__":
    main()
