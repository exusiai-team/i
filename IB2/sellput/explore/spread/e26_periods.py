"""候选结构在三段真实数据（P0 / DEV / REP）上的稳定性，VRP ≥ 0.15，两档流动性门槛（FINAL 严格 / 放宽）。
spread 风险 4%/20%，CSP 名义 48%（单笔 12%）。夏普基本与仓位无关，只看方向与稳定性。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

daily, q, feats, ch = load_local("SOXL")
chz = with_zero_strike(ch)
al = allow_by(feats, pl.col("vrp") >= 0.15)
F = SP.FINAL
LIQ = {"strict": dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50), "rs30": dict(min_vol=0, max_rel_spread=0.30, min_vol_long=0)}
CAND = {"A FINAL 14d tp.5 .10": dict(),
        "B 21d tp.7 .10": dict(dte=(18, 21, 25), tp=0.7),
        "C 21d tp.7 .05": dict(dte=(18, 21, 25), tp=0.7, long_delta=0.05),
        "E 14d tp.7 .05": dict(tp=0.7, long_delta=0.05),
        "F 30d tp.7 .05": dict(dte=(25, 30, 35), tp=0.7, long_delta=0.05),
        "D 21d tp.7 CSP": dict(dte=(18, 21, 25), tp=0.7, long_delta=0.0)}
rows = []
for ln, lk in LIQ.items():
    for cn, kw in CAND.items():
        csp = kw.get("long_delta") == 0.0
        sp = replace(F, **lk, **kw, risk=0.12 if csp else 0.04, max_risk=0.48 if csp else 0.20)
        if csp:
            sp = replace(sp, min_vol_long=0)
        rows.append(dict(liq=ln, cand=cn, **evaluate(chz if csp else ch, daily, feats, sp, al, csp=csp)))
res = pl.DataFrame(rows)
res.write_parquet(HERE / "e26.parquet")
print(res.select("liq", "cand", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_P0", "dd_DEV", "dd_REP",
                 "n_P0", "n_DEV", "n_REP"))
