import unittest
from datetime import date
import numpy as np
import n2_screen as N
import sys
sys.path.insert(0,str(N.C.OPT))
from bt import Leg

class PayoffTests(unittest.TestCase):
    def setUp(self):
        self.legs=[Leg(date(2026,10,2),"P",100,-1),Leg(date(2026,10,2),"P",95,2)]
    def test_loss_trough_and_deep_recovery(self):
        self.assertEqual(N.payoff(self.legs,105),0)
        self.assertEqual(N.payoff(self.legs,95),-500)
        self.assertEqual(N.payoff(self.legs,90),0)
        self.assertEqual(N.payoff(self.legs,80),1000)
    def test_fees_below_long_strike(self):
        self.assertAlmostEqual(N.exact_risk(self.legs,-100),403.9,places=8)
        self.assertAlmostEqual(N.exact_risk(self.legs,100),603.9,places=8)
    def test_dense_loss_bound(self):
        cost=-123.45
        risk=N.exact_risk(self.legs,cost)
        for spot in np.r_[np.linspace(0,150,10001),np.nextafter(95.0,-np.inf),95.0,100.0]:
            net=N.payoff(self.legs,spot)-cost-1.95-0.65*sum(abs(l.qty) for l in self.legs if l.strike>spot)
            self.assertGreaterEqual(net,-risk-1e-8)
    def test_baseline_vertical_itm_fees(self):
        legs=[Leg(date(2026,10,2),"P",100,-1),Leg(date(2026,10,2),"P",90,1)]
        self.assertAlmostEqual(N.exact_risk(legs,-100),902.6)

if __name__ == "__main__":
    unittest.main()
