"""引擎手算核对：一笔 SPXW put spread。"""
from datetime import date
import polars as pl
from bt import Book, Leg
from chain import enrich
from data import load
from books import settle_prices
q = enrich(load("SPXW", 60, end=date(2023, 11, 30)))
b = Book(q, settle_prices("SPXW"), fee=1.2, slip=0.5)
t0 = date(2023, 7, 3)
E = b.expiry(t0, 30, 25, 35)
s = b.by_delta(t0, E, "P", -0.15)
l = b.by_strike(t0, E, "P", s["strike"] - 50)
print(E, s["strike"], s["bid"], s["ask"], l["strike"], l["bid"], l["ask"])
tr = b.open(t0, [Leg(E, "P", s["strike"], -1), Leg(E, "P", l["strike"], 1)])
print("cost0", tr.cost0, "risk", tr.risk)
tr = b.run(tr, tp=0.5)
print(tr.exit, tr.dates[0], tr.dates[-1], "total", tr.total)
ls = b.series(tr.legs[0])[tr.dates[-1]]; ll = b.series(tr.legs[1])[tr.dates[-1]]
print("exit quotes short", ls["bid"], ls["ask"], "long", ll["bid"], ll["ask"])
# 手算：开仓 credit(半滑点) 与平仓成本
hs = lambda r: (r["ask"]-r["bid"])/2
c_open = (s["mid"] - 0.5*hs(s)) - (l["mid"] + 0.5*hs(l))
c_close = (ls["mid"] + 0.5*hs(ls)) - (ll["mid"] - 0.5*hs(ll))
print("hand", (c_open - c_close)*100 - 4*1.2)
# 持有到期
tr2 = b.run(b.open(t0, tr.legs))
S = settle_prices("SPXW")[E]
print("expiry", tr2.exit, "S", S, "total", tr2.total, "hand", c_open*100 - 2*1.2 - 100*(max(s["strike"]-S,0)-max(l["strike"]-S,0)))
