"""$25k 整数张数（官方 SP.simulate）：长腿 Δ / 到期 / 止盈 候选在 P0 / DEV / REP / 全段上的表现，单笔 8% / 合计 40%。
e26 是小数张数口径；这里看 $25k 账户实际能开出多少张。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *

daily, q, feats, ch = load_local("SOXL")
chz = SP.csp_chains(ch)
F = SP.FINAL
CAND = {"old 14d tp.5 .10": dict(dte=(11, 14, 18), long_delta=0.10, tp=0.5),
        "21d tp.7 .05": dict(), "21d tp.7 .10": dict(long_delta=0.10), "21d tp.7 .15": dict(long_delta=0.15),
        "21d tp.5 .10": dict(long_delta=0.10, tp=0.5), "14d tp.7 .10": dict(dte=(11, 14, 18), long_delta=0.10)}
rows = []
for k, per in {**PERIODS3, "FULL": FULL}.items():
    for cn, kw in CAND.items():
        _, eq, acct = SP.backtest(ch, daily, feats, replace(F, **kw), period=per)
        m = SP.metrics(eq, acct)
        rows.append(dict(per=k, cand=cn, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"], ml=float(acct["max_loss"].median())))
    _, eq, acct = SP.backtest_csp(chz, daily, feats, period=per)
    m = SP.metrics(eq, acct)
    rows.append(dict(per=k, cand="CSP 100% 21d tp.7", cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"], ml=float(acct["max_loss"].median())))
res = pl.DataFrame(rows)
print(res.pivot(on="per", index="cand", values=["sh", "cagr", "dd", "n"]))
