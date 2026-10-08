"""只用真实数据：FINAL 各仓位档（$25k 整数张数、官方 SP.simulate）在 P0 / DEV / REP / 全段的表现，
外加最差一笔（占开仓日权益）、最差月份、同时在场的最大亏损合计上限。对照满额 / 半额 CSP。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

daily, q, feats, ch = load_local("SOXL")
chz = SP.csp_chains(ch)
F = SP.FINAL
rows = []
for k, per in {**PERIODS3, "FULL": FULL}.items():
    runs = {f"spread {r:.0%}/{5 * r:.0%}": SP.backtest(ch, daily, feats, replace(F, risk=r, max_risk=5 * r), period=per) for r in (0.02, 0.04, 0.06, 0.08, 0.12)}
    runs |= {f"CSP {x:.0%}": SP.backtest_csp(chz, daily, feats, notional=x, period=per) for x in (0.5, 1.0)}
    for name, (_, eq, acct) in runs.items():
        m = SP.metrics(eq, acct)
        pr = per_round(acct, eq)
        mo = SP.monthly_returns(eq)["m_ret"]
        rows.append(dict(per=k, size=name, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"],
                         worst_trade=float(pr.min()) if len(pr) else None, worst_month=float(mo.min()),
                         max_at_risk=float((eq["at_risk"] / eq["equity"]).max())))
res = pl.DataFrame(rows)
res.write_parquet(HERE / "e34.parquet")
print(res.filter(pl.col("per") == "FULL"))
print(res.pivot(on="per", index="size", values="sh"))
