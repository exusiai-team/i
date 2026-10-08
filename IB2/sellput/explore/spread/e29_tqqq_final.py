"""跨标的复核：新 FINAL（21 天 0.30/0.05Δ 止盈 70%）vs 旧 FINAL vs 同信号 CSP，在 TQQQ 真实数据三段上（VRP ≥ 0.15，严格流动性）。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *

t = "TQQQ"
end = date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
al = allow_by(feats, pl.col("vrp") >= 0.15)
per = {"P0": P0, "DEV": SP.DEV, "REP": (SP.REPORT[0], end)}
NEW = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, long_delta=0.05, risk=0.04, max_risk=0.20)
CAND = {"old FINAL 14d tp.5 .10": (replace(SP.FINAL, risk=0.04, max_risk=0.20), False),
        "new 21d tp.7 .05": (NEW, False),
        "new 21d tp.7 .10": (replace(NEW, long_delta=0.10), False),
        "CSP 21d tp.7 (48%)": (replace(NEW, long_delta=0.0, min_vol_long=0, risk=0.12, max_risk=0.48), True)}
rows = []
for vr in (0.10, 0.15):
    al = allow_by(feats, pl.col("vrp") >= vr)
    for cn, (sp, csp) in CAND.items():
        rows.append(dict(vrp=vr, cand=cn, **evaluate(chz if csp else ch, daily, feats, sp, al, per, ticker=t, csp=csp)))
res = pl.DataFrame(rows)
print(res.select("vrp", "cand", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_DEV", "dd_REP", "n_P0", "n_DEV", "n_REP"))
