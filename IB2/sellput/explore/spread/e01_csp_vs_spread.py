"""同一个开仓信号（VRP≥0.15、14 天、0.30Δ 短腿、50% 止盈）：CSP 全额现金担保 vs spread 各档风险预算。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
daily, q, feats, ch = load()
chz = with_zero_strike(ch)
rows = []
F = SP.FINAL
for name, per in (("dev", SP.DEV), ("rep", SP.REPORT)):
    for lev in (0.5, 1.0):
        sp = replace(F, long_delta=0.0, min_vol_long=0, risk=lev, max_risk=lev)
        tr, eq, acct, m = run(chz, daily, feats, sp, SP.FINAL_VRP, per, csp=True)
        pr = per_round(acct, eq)
        rows.append(dict(per=name, strat=f"CSP x{lev}", **brief(m), pr_med=np.median(pr) if len(pr) else None, pr_worst=pr.min() if len(pr) else None))
    for r in (0.04, 0.08, 0.12, 0.16, 0.20):
        sp = replace(F, risk=r, max_risk=5 * r)
        tr, eq, acct, m = run(ch, daily, feats, sp, SP.FINAL_VRP, per)
        pr = per_round(acct, eq)
        rows.append(dict(per=name, strat=f"spread r{r:.2f}", **brief(m), pr_med=np.median(pr), pr_worst=pr.min()))
pl.Config.set_tbl_rows(50); pl.Config.set_tbl_width_chars(250)
df = pl.DataFrame(rows)
print(df.select("per","strat","cagr","max_dd","sharpe","trades","avg_at_risk","pr_med","pr_worst"))
