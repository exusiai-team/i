import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _panel import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
import sys
p = pl.read_parquet(HERE / "panel_SOXL.parquet")
pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
vrp = float(sys.argv[1]) if len(sys.argv) > 1 else 0.15
tp = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
f = p.filter((pl.col("vrp") >= vrp) & (pl.col("tp") == tp) & pl.col("per").is_in(["DEV", "REP"]))
rows = []
for (sd, ld, dte, per), g in f.group_by("sd", "ld", "dte_t", "per"):
    rows.append(dict(sd=sd, ld=ld, dte=dte, per=per, **stats(g)))
t = pl.DataFrame(rows).pivot("per", index=["sd", "ld", "dte"], values=["n", "mean", "sh", "full_loss", "capday"]).sort("dte", "sd", "ld")
t = t.with_columns(pl.min_horizontal("sh_DEV", "sh_REP").alias("sh_min"))
print(t)
