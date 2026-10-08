"""16 年合成复核：7 天一轮 vs 21 天 FINAL，同信号（none / ma200 / 代理 VRP ≥ 0.15），单笔 2% / 4% / 8%。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *

t, end = "SOXL", date(2026, 9, 24)
daily, q, feats, ch = load_local(t, end=end)
surf = Surface(t, q, feats); surf.k = 1.10
pf = proxy_frame(t).with_columns((pl.col("close") / pl.col("close").rolling_mean(200)).alias("ma200"))
S16 = date(2010, 7, 1)
days16 = pf.filter(pl.col("date").is_between(S16, end))["date"].to_list()
SIG = {"none": None, "ma200": set(pf.filter(pl.col("ma200") > 1)["date"].to_list()), "vrp15": proxy_allow(t, surf, pf, 0.15)[0]}
base = replace(SP.FINAL, min_vol=0, max_rel_spread=9, min_vol_long=0)
STRUCT = {"21d FINAL .30/.10 tp.7": dict(),
          "7d .30/.05 tp.5": dict(dte=(5, 7, 9), long_delta=0.05, tp=0.5),
          "7d .20/.05 tp.5": dict(dte=(5, 7, 9), delta=0.20, long_delta=0.05, tp=0.5)}
rows = []
for sn, al in SIG.items():
    for stn, kw in STRUCT.items():
        f, p = synth_trades(t, surf, pf, replace(base, **kw), S16, end, allow=al)
        for r in (0.02, 0.04, 0.08):
            eq, acct, m = account([(f, p)], days16, replace(base, **kw, risk=r, max_risk=5 * r))
            rows.append(dict(sig=sn, struct=stn, risk=r, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"],
                             full_loss=float((f["ror"] < -0.9).mean())))
print(pl.DataFrame(rows))
