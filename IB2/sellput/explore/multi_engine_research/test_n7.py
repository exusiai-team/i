"""Synthetic fixtures only; these prices are not research observations."""
import unittest
from datetime import date
import numpy as np
import polars as pl
import n7_reverse_pair as X
from bt import Book,Leg,Trade

class ReversePairTests(unittest.TestCase):
    def setUp(self):
        self.a,self.b,self.e = date(2025,3,3),date(2025,3,4),date(2025,3,5)
        self.cal=[self.a,self.b,self.e]
        def row(d,k,mid,half,f):
            return dict(date=d,expiration=self.e,right="P",strike=float(k),bid=mid-half,ask=mid+half,mid=mid,iv=.2,delta=-.2,F=float(f),T=.01)
        self.iq=pl.DataFrame([row(d,190,2.,.2,200) for d in self.cal[:2]])
        self.rq=pl.DataFrame([row(d,k,m,h,2000) for d in self.cal[:2] for k,m,h in [(1900,25.,1.),(1800,5.,.5)]])
        self.iwm=Book(self.iq,{self.e:185},fee=.65,slip=.5)
        self.rut=Book(self.rq,{self.e:1850},fee=1.2,slip=.5)
        self.source=Trade(self.a,[Leg(self.e,"P",190,-1),Leg(self.e,"P",180,1)],-100,900,dates=self.cal,pnl=np.zeros(3),exit="expiry",info={"stream":"iwm_mon2"})

    def test_settlement_fees_and_integer_cash_account(self):
        b,reason=X.build(self.iwm,self.rut,self.source,self.cal)
        self.assertIsNone(reason)
        self.assertEqual(b.info["iwm_contracts"],10)
        # The two expiry intrinsic amounts cancel; 10 IWM + one RUT leg are ITM.
        expected=-b.cost-b.fee-10*.65-1.2
        self.assertAlmostEqual(float(b.pnl.sum()),expected)
        result=X.account(self.cal,[b],25000)
        self.assertEqual(result["orders"][0]["bundles"],2)
        self.assertAlmostEqual(result["equity"][-1],25000+2*expected)
        self.assertLess(result["max_error"],1e-8)
        self.assertLessEqual(2*b.risk,25000)

    def test_future_missing_quote_never_changes_entry(self):
        full,_=X.build(self.iwm,self.rut,self.source,self.cal)
        short=Book(self.rq.filter(pl.col("date")==self.a),{self.e:1850},fee=1.2,slip=.5)
        stale,_=X.build(self.iwm,short,self.source,self.cal)
        worst,_=X.build(self.iwm,short,self.source,self.cal,"worst")
        for b in (stale,worst):
            self.assertEqual((b.cost,b.risk),(full.cost,full.risk))
            self.assertEqual(b.pnl[0],full.pnl[0])
            self.assertAlmostEqual(float(b.pnl.sum()),float(full.pnl.sum()))
            self.assertEqual(b.info["stale_rut"],[self.b])
        self.assertLess(worst.pnl[1],stale.pnl[1])

    def test_invalid_entry_cannot_create_a_trade(self):
        invalid=self.rq.with_columns(pl.lit(-1.0).alias("bid"))
        b,reason=X.build(self.iwm,Book(invalid,{self.e:1850},fee=1.2,slip=.5),self.source,self.cal)
        self.assertIsNone(b)
        self.assertEqual(reason,"missing_entry_quote")

    def test_same_day_realized_loss_reduces_available_funding(self):
        info=dict(stream="test",rut_short=100,rut_long=90,iwm_contracts=10)
        first=X.Bundle(self.a,[self.a,self.b],np.array([0.,-250.]),100,0,400,info)
        second=X.Bundle(self.b,[self.b,self.e],np.array([0.,50.]),50,0,300,info)
        r=X.account(self.cal,[first,second],1000)
        self.assertEqual([o["bundles"] for o in r["orders"]],[2,1])
        self.assertEqual(r["orders"][1]["entry_budget"],500)
        self.assertEqual(r["equity"][-1],550)

if __name__=="__main__":
    unittest.main()
