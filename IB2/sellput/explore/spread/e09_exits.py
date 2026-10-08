import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
daily, q, feats, ch = load_local("SOXL")
F = feats_plus(daily, q, feats)
pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
rows = []
for dte in ((11, 14, 18), (18, 21, 25), (25, 30, 35)):
    for sig, expr in (("vrp>=0.15", pl.col("vrp") >= 0.15), ("vr20>=1.2", pl.col("vr20") >= 1.2)):
        al = allow_by(F, expr)
        for tp in (0.3, 0.5, 0.7, None):
            for xd in (0, 3, 7):
                if xd >= dte[1] - 5:
                    continue
                sp = replace(SP.FINAL, dte=dte, tp=tp, exit_dte=xd)
                rows.append(dict(dte=dte[1], sig=sig, tp=tp or 0, xd=xd, **evaluate(ch, daily, F, sp, al)))
t = pl.DataFrame(rows)
t.write_parquet(HERE / "e09.parquet")
print(t.select("dte", "sig", "tp", "xd", "sh_min", "sh_P0", "sh_DEV", "sh_REP", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_DEV").sort("sh_min", descending=True).head(30))
