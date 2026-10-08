import unittest
from datetime import date
from types import SimpleNamespace
import sys
import numpy as np
import polars as pl
import n6_same_index as H
sys.path.insert(0,str(H.C.OPT))
from bt import Book,Leg,Trade

class HedgeTests(unittest.TestCase):
    def test_integer_hedge_respects_single_budget(self):
        hedge=SimpleNamespace(risk=402.4,info={"iwm_forward":200.0,"rut_forward":2000.0})
        for h in (0.5,1.0):
            n,m=H.units_with_hedge(19,h,hedge,800,15200)
            self.assertEqual(n,int(n));self.assertEqual(m,int(m))
            self.assertLessEqual(n*800+m*hedge.risk,15200+1e-8)
            self.assertLessEqual(n,19)
    def test_missing_entry_does_not_create_free_hedge(self):
        self.assertEqual(H.units_with_hedge(19,1,None,800,15200),(19,0))
    def test_future_missing_quote_does_not_cancel_entry(self):
        a,b,e=date(2025,3,3),date(2025,3,4),date(2025,3,5)
        rows=[]
        for d,mid in ((a,10.0),(b,15.0)):
            rows.append(dict(date=d,expiration=e,right="P",strike=2000.0,bid=mid-1,ask=mid+1,mid=mid,iv=.2,delta=-.2,F=2100.0,T=.01))
        source=Trade(a,[Leg(e,"P",200,-1),Leg(e,"P",190,1)],-100,900,dates=[a,b,e],pnl=np.zeros(3),exit="expiry",info={"stream":"iwm_mon2"})
        q=pl.DataFrame(rows)
        full=Book(q,{e:1990},fee=1.2,slip=.5)
        truncated=Book(q.filter(pl.col("date")==a),{e:1990},fee=1.2,slip=.5)
        x,_=H.make_hedge(full,source,210,[a,b,e])
        y,reason=H.make_hedge(truncated,source,210,[a,b,e])
        self.assertIsNone(reason)
        self.assertEqual(x.cost0,y.cost0);self.assertEqual(x.risk,y.risk)
        self.assertEqual(x.pnl[0],y.pnl[0])
        self.assertEqual(y.info["stale_days"],[b])
        self.assertAlmostEqual(x.total,y.total)
        z,_=H.make_hedge(truncated,source,210,[a,b,e],gap_mark="zero")
        self.assertEqual(z.pnl[0],y.pnl[0]);self.assertAlmostEqual(z.total,y.total)

if __name__=="__main__":
    unittest.main()
