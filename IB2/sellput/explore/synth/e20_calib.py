"""校准合成 IV 倍数 k：同一批开仓日（真实 VRP 放行），合成 vs 真实的 权利金/宽度 与 每笔 ror 均值。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *

for t, end in (("SOXL", date(2026, 9, 24)), ("TQQQ", date(2026, 8, 31))):
    daily, q, feats, ch = load_local(t, end=end)
    surf = Surface(t, q, feats); pf = proxy_frame(t)
    al = allow_by(feats, pl.col("vrp") >= 0.15)
    per = (date(2023, 7, 3), end)
    sp = replace(SP.FINAL, dte=(18, 21, 25), tp=0.5, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
    fr, _ = trades_for(ch, daily, feats, sp, None, *per, ticker=t, allow=al)
    print(t, "real  cw", round(fr["credit_w"].mean(), 4), "ror", round(fr["ror"].mean(), 4), "n", fr.height)
    for k in (1.0, 1.03, 1.06, 1.09, 1.12):
        surf.k = k
        fs, _ = synth_trades(t, surf, pf, sp, *per, allow=al)
        print(f"  k={k}: synth cw {fs['credit_w'].mean():.4f} ror {fs['ror'].mean():.4f} n {fs.height}")
