"""把 SOXL 上的规则族原样搬到别的标的（不重新调参），看三段是否都成立。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys, itertools
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
t = sys.argv[1]
end = date(2026, 9, 24) if (CACHE / t / f"{t}_put_eod_dte45_202609_partial.parquet").exists() else date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
F = feats_plus(daily, q, feats)
rows = []
LIQ = {"v200": dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50), "rs20": dict(min_vol=0, max_rel_spread=0.20, min_vol_long=0)}
SIG = {"none": pl.lit(True), "vrp>=0.15": pl.col("vrp") >= 0.15, "vr20>=1.2": pl.col("vr20") >= 1.2, "vr20>=1.3": pl.col("vr20") >= 1.3}
for (ln, lk), (sn, se), dte, tp, ld in itertools.product(LIQ.items(), SIG.items(), ((11, 14, 18), (18, 21, 25), (25, 30, 35)), (0.5, 0.7), (0.10, 0.15)):
    sp = replace(SP.FINAL, dte=dte, tp=tp, long_delta=ld, **lk)
    rows.append(dict(liq=ln, sig=sn, dte=dte[1], tp=tp, ld=ld, **evaluate(ch, daily, F, sp, allow_by(F, se), ticker=t)))
r = pl.DataFrame(rows)
r.write_parquet(HERE / f"e12_{t}.parquet")
cols = ["liq", "sig", "dte", "tp", "ld", "sh_min", "sh_P0", "sh_DEV", "sh_REP", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_P0", "dd_DEV", "dd_REP", "n_DEV", "n_REP"]
print(t, "end", end)
print(r.select(cols).sort("sh_min", descending=True).head(25))
print(r.group_by("sig", "dte").agg(pl.col("sh_min").median(), (pl.col("sh_min") > 0.5).mean().alias("frac>0.5"), pl.col("cagr_DEV").median(), pl.col("cagr_REP").median(), pl.col("dd_DEV").median()).sort("sig", "dte"))
