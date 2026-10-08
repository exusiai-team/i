"""合成的深虚值长腿（Δ .02）是否被低估：同窗口、同开仓日（真实 VRP / ma200 放行），真实 vs 合成的
长腿价格 / 宽度 / 权利金占宽度 / 每笔 ror。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *

t = "SOXL"
end = date(2026, 9, 24)
daily, q, feats, ch = load_local(t, end=end)
surf = Surface(t, q, feats); surf.k = 1.10
pf = proxy_frame(t)
S0 = date(2023, 7, 3)
al = allow_by(feats, pl.col("vrp") >= 0.15)
base = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
rows = []
for ld in (0.10, 0.05, 0.02):
    sp = replace(base, long_delta=ld)
    fr, _ = trades_for(ch, daily, feats, sp, None, S0, end, ticker=t, allow=al)
    fs, _ = synth_trades(t, surf, pf, sp, S0, end, allow=al)
    for src, f in (("real", fr), ("syn", fs)):
        f = f.with_columns((1 - pl.col("K_long") / pl.col("S")).alias("otm_long"), (pl.col("width") / pl.col("S")).alias("w_S"))
        rows.append(dict(ld=ld, src=src, n=f.height, otm_short=f["otm"].mean(), otm_long=f["otm_long"].mean(), w_S=f["w_S"].mean(),
                         cw=f["credit_w"].mean(), ror=f["ror"].mean(), full_loss=(f["ror"] < -0.9).mean(), win=(f["pnl"] > 0).mean()))
print(pl.DataFrame(rows))
