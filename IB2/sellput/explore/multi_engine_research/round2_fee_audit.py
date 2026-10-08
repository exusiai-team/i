"""Quantify cached expiry-fee convention; never change production or source caches."""
from __future__ import annotations
import common as C
import run_research as R
import n2_screen as N

def main():
    cx=R.ctx()
    import accounting as ac
    import gate_lib as gl
    rows=[]
    for tier,basis,slip,capital in cx.conditions():
        baseline=cx.run(tier,basis,slip,capital)
        fixed=[];itms=0
        for tr in cx.trades(tier,basis,slip):
            if tr.exit=="expiry":
                spot=cx.spot[cx.sym[tr.info["stream"]]][tr.dates[-1]]
                itms+=sum(abs(l.qty) for l in tr.legs if l.strike>spot)
                fixed.append(N.baseline_with_expiry_fees(tr,spot))
            else:
                fixed.append(tr)
        corrected=ac.simulate(fixed,cx.cal,gl.RISK_FRAC,capital,cx.spot,cx.sym,cx.S.tail_scen(tier),cx.S.TAIL_CAP[tier])
        ac.reconcile(corrected,capital)
        old=C.stats(cx.cal,baseline["eq"]["equity"].to_numpy())
        new=C.stats(cx.cal,corrected["eq"]["equity"].to_numpy())
        row=dict(tier=tier,basis=basis,slip=slip,capital=capital,raw_itm_leg_units=itms,original_cagr=old["cagr"],original_maxdd=old["maxdd"],aligned_cagr=new["cagr"],aligned_maxdd=new["maxdd"],dcagr_pp=100*(new["cagr"]-old["cagr"]),ddepth_pp=100*(old["maxdd"]-new["maxdd"]))
        rows.append(row)
        if basis=="readme" and capital==25000:
            print(row,flush=True)
    N.dump_csv(C.OUT/"round2_expiry_fee_audit.csv",rows)
    C.write_json(C.OUT/"round2_fee_audit_checks.json",dict(conditions=len(rows),hashes=cx.check_hashes(),convention="Add 0.65 per ITM contract on expiry day to cached intrinsic settlement; still no closing spread or assignment model."))

if __name__=="__main__":
    main()
