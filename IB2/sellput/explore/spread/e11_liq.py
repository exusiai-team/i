import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
from _base import *
t = sys.argv[1]
daily, q, feats, ch = load_local(t, end=date(2026, 8, 31))
liq = SP.liquidity_map(q.filter(pl.col("date") >= date(2025, 9, 1)), by="adelta", bins=(0, .05, .10, .15, .20, .25, .30, .35, .40, .50),
                       dte_bins=(0, 7, 10, 14, 18, 25, 35, 45))
print(t, "S range", daily["close"].min(), daily["close"].max())
print("vol median"); print(liq.pivot("dte_b", index="bucket", values="vol_med"))
print("rel spread median"); print(liq.pivot("dte_b", index="bucket", values="rel_spread_med"))
F = feats_plus(daily, q, feats)
print(F.select(pl.col("iv_atm", "rv20", "vrp", "vr20").quantile(0.5).name.suffix("_q50"), pl.col("vrp", "vr20").quantile(0.8).name.suffix("_q80"),
               (pl.col("vrp") >= 0.15).mean().alias("frac_vrp15"), (pl.col("vr20") >= 1.2).mean().alias("frac_vr12")))
