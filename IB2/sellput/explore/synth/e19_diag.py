import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *
t = "SOXL"
daily, q, feats, ch = load_local(t)
surf = Surface(t, q, feats); pf = proxy_frame(t)
al, px = proxy_allow(t, surf, pf, 0.15)
px = px.with_columns((pl.col("close").log().diff().shift(-14).rolling_std(14).shift(-13) * np.sqrt(252)).alias("fwd_rv14"),
                     pl.col("date").dt.year().alias("y"))
real = feats.select("date", "iv_atm")
px = px.join(real, on="date", how="left")
print(px.group_by("y").agg(pl.col("iv7").mean(), pl.col("rv20").mean(), pl.col("fwd_rv14").mean(), pl.col("iv_atm").mean(),
                           (pl.col("iv7") / pl.col("rv20")).median().alias("iv/rv20_med"), pl.col("vxn").mean(),
                           (pl.col("rv60_sox") / pl.col("rv60_qqq")).mean().alias("soxratio")).sort("y"))
sp = replace(SP.FINAL, dte=(11, 14, 18), tp=0.7, min_vol=0, max_rel_spread=9, min_vol_long=0)
f, p = synth_trades(t, surf, pf, sp, date(2010, 7, 1), date(2026, 9, 24))
print(f.with_columns(pl.col("t").dt.year().alias("y")).group_by("y").agg(pl.len().alias("n"), pl.col("ror").mean().alias("mean_ror"), (pl.col("ror") > 0).mean().alias("win"),
      (pl.col("ror") < -0.9).mean().alias("full"), pl.col("credit_w").mean().alias("cw"), pl.col("otm").mean(), (pl.col("width") / pl.col("S")).mean().alias("w_pct"),
      pl.col("hold").mean()).sort("y"))
