"""定稿对照：新 FINAL（21 天 0.30/0.05Δ 止盈 70%，严格流动性，VRP ≥ 0.15）各仓位 vs 同信号 CSP（满额现金担保 = 用户原做法）。
真实 2023-07 → 2026-09 全段 + 16 年合成（代理 VRP，偏悲观的下界）。每轮收益两种口径：
ror = 单笔盈亏 / 占用资金（spread 的最大亏损、CSP 的行权价）；pr = 单笔盈亏 / 开仓日账户权益。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

t, end = "SOXL", date(2026, 9, 24)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
surf = Surface(t, q, feats); surf.k = 1.10
pf = proxy_frame(t)
S16 = date(2010, 7, 1)
days_real = daily.filter(pl.col("date").is_between(*FULL))["date"].to_list()
days16 = pf.filter(pl.col("date").is_between(S16, end))["date"].to_list()
al_r, al_s = allow_by(feats, pl.col("vrp") >= 0.15), proxy_allow(t, surf, pf, 0.15)[0]
import sys
LD = float(sys.argv[1]) if len(sys.argv) > 1 else 0.10
NEW = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, long_delta=LD)
CSP = replace(NEW, long_delta=0.0, min_vol_long=0)
SIZES = [("CSP 100%", CSP, 0.25, 1.0), ("CSP 50%", CSP, 0.125, 0.5)] + [(f"spread {r:.0%}/{5 * r:.0%}", NEW, r, 5 * r) for r in (0.02, 0.03, 0.04, 0.06, 0.08)]
TR = {("real", "csp"): trades_for(chz, daily, feats, CSP, None, *FULL, ticker=t, csp=True, allow=al_r),
      ("real", "sp"): trades_for(ch, daily, feats, NEW, None, *FULL, ticker=t, allow=al_r),
      ("syn16", "csp"): synth_trades(t, surf, pf, replace(CSP, min_vol=0, max_rel_spread=9), S16, end, allow=al_s),
      ("syn16", "sp"): synth_trades(t, surf, pf, replace(NEW, min_vol=0, max_rel_spread=9, min_vol_long=0), S16, end, allow=al_s)}
rows = []
for src, days in (("real", days_real), ("syn16", days16)):
    yrs = (days[-1] - days[0]).days / 365.25
    for name, sp0, r, mr in SIZES:
        f, p = TR[(src, "csp" if sp0 is CSP else "sp")]
        sp = replace(sp0, risk=r, max_risk=mr)
        eq, acct, m = account([(f, p)], days, sp)
        pr = per_round(acct, eq)
        a = acct.filter(pl.col("pnl_acct").is_not_null())
        yr = (eq.group_by_dynamic("date", every="1y").agg(pl.col("equity").last())
              .with_columns(pl.col("equity").pct_change().fill_null(pl.col("equity") / 25_000 - 1).alias("r")))
        rows.append(dict(src=src, size=name, rounds_yr=len(pr) / yrs, ror_mean=float(a["ror"].mean()), pr_mean=float(pr.mean()),
                         pr_med=float(np.median(pr)), pr_worst=float(pr.min()), cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"],
                         at_risk=m["avg_at_risk"], worst_yr=float(yr["r"].min()), win=m["win_rate"]))
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e27_ld{LD}.parquet")
print(res)
