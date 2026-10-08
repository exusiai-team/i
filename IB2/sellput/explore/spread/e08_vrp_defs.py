import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
daily, q, feats, ch = load_local("SOXL")
F = feats_plus(daily, q, feats)
pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
print(F.select(pl.col("vrp", "vr20", "vr10", "vrp14", "vr20_14").quantile(0.5).name.suffix("_q50"), pl.col("vrp", "vr20").quantile(0.8).name.suffix("_q80")))
rows = []
SIGS = [("none", pl.lit(True))] + [(f"vrp>={x}", pl.col("vrp") >= x) for x in (0.05, 0.10, 0.15, 0.20)] \
     + [(f"vr20>={x}", pl.col("vr20") >= x) for x in (1.1, 1.2, 1.3, 1.4)] \
     + [(f"vr10>={x}", pl.col("vr10") >= x) for x in (1.1, 1.2, 1.3, 1.5)] \
     + [(f"vrp14>={x}", pl.col("vrp14") >= x) for x in (0.10, 0.15)] + [(f"vr20_14>={x}", pl.col("vr20_14") >= x) for x in (1.2, 1.3)]
for liq in ("v200", "rs25"):
    kw = dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50) if liq == "v200" else dict(min_vol=0, max_rel_spread=0.25, min_vol_long=0)
    for dte in ((11, 14, 18), (18, 21, 25)):
        sp = replace(SP.FINAL, dte=dte, **kw)
        for name, expr in SIGS:
            rows.append(dict(liq=liq, dte=dte[1], sig=name, **evaluate(ch, daily, F, sp, allow_by(F, expr))))
t = pl.DataFrame(rows)
print(t.select("liq", "dte", "sig", "sh_min", "sh_P0", "sh_DEV", "sh_REP", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_P0", "dd_DEV", "dd_REP", "n_P0", "n_DEV", "n_REP"))
t.write_parquet(HERE / "e08.parquet")
