import unittest
from datetime import date
import sys
import numpy as np
import n2_screen as N
import n3_screen as U
import run_research as R
sys.path.insert(0,str(N.C.OPT))
from bt import Leg

class MixedPayoffTests(unittest.TestCase):
    def test_upside_call_adds_exact_premium_and_fees_to_worst_loss(self):
        exp=date(2026,10,2)
        put=[Leg(exp,"P",100,-1),Leg(exp,"P",90,1)]
        legs=put+[Leg(exp,"C",105,1)]
        self.assertAlmostEqual(U.risk(legs,-70)-N.exact_risk(put,-100),30.65,places=8)
        self.assertEqual(U.payoff(legs,115),1000)
        self.assertEqual(U.payoff(legs,85),-1000)
    def test_exact_bound_for_mixed_payoff(self):
        exp=date(2026,10,2)
        legs=[Leg(exp,"P",100,-1),Leg(exp,"P",90,1),Leg(exp,"C",105,1)]
        risk=U.risk(legs,-70)
        for spot in np.linspace(0,200,10001):
            fees=1.95+0.65*sum(abs(l.qty) for l in legs if (spot<l.strike if l.right=="P" else spot>l.strike))
            self.assertGreaterEqual(U.payoff(legs,spot)+70-fees,-risk-1e-8)
    def test_naked_short_call_is_rejected(self):
        with self.assertRaises(AssertionError):
            U.risk([Leg(date(2026,10,2),"C",100,-1)],-20)
    def test_baseline_fee_alignment_and_input_immutability(self):
        cx=R.ctx()
        checked=0
        for slip in (0.5,1.0):
            for basis in ("readme","patched"):
                for tr in cx.trades("B4",basis,slip):
                    if not tr.info["stream"].startswith("iwm") or tr.exit!="expiry":
                        continue
                    spot=cx.spot["IWM"][tr.dates[-1]]
                    fees=0.65*sum(abs(l.qty)*(1+(spot<l.strike)) for l in tr.legs)
                    original=tr.pnl.copy()
                    corrected=N.baseline_with_expiry_fees(tr,spot)
                    self.assertAlmostEqual(corrected.total,N.payoff(tr.legs,spot)-tr.cost0-fees,places=7)
                    np.testing.assert_array_equal(tr.pnl,original)
                    checked+=1
        self.assertGreater(checked,2500)
        cx.check_hashes()

if __name__=="__main__":
    unittest.main()
