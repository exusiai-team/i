"""$25k 账户整数张数：新 FINAL 各仓位档能不能开出仓（单张最大亏损 vs 单笔预算），与小数张数口径的差距；同信号 CSP 对照。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *

daily, q, feats, ch = load_local("SOXL")
chz = with_zero_strike(ch)
al = allow_by(feats, pl.col("vrp") >= 0.15)
NEW = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, long_delta=0.05)
CSP = replace(NEW, long_delta=0.0, min_vol_long=0)
rows = []
for k, per in {**PERIODS3, "FULL": FULL}.items():
    days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
    fs, ps = trades_for(ch, daily, feats, NEW, None, *per, allow=al)
    fc, pc = trades_for(chz, daily, feats, CSP, None, *per, csp=True, allow=al)
    for name, f, p, sp in [(f"spread {r:.0%}/{5 * r:.0%}", fs, ps, replace(NEW, risk=r, max_risk=5 * r)) for r in (0.04, 0.06, 0.08)] + \
                          [(f"CSP {x:.0%}", fc, pc, replace(CSP, risk=x / 4, max_risk=x)) for x in (0.5, 1.0)]:
        for frac in (True, False):
            eq, acct, m = account([(f, p)], days, sp, frac=frac)
            rows.append(dict(per=k, size=name, frac=frac, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"],
                             ml_med=float(f["max_loss"].median())))
res = pl.DataFrame(rows)
print(res.pivot(on="frac", index=["per", "size", "ml_med"], values=["cagr", "dd", "sh", "n"]))
