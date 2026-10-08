import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _panel import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
p = pl.read_parquet(HERE / "panel_SOXL.parquet")
pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
f = p.filter((pl.col("vrp") >= 0.15) & (pl.col("tp") == 0.5) & pl.col("per").is_in(["DEV", "REP"]) & (pl.col("ld") > 0))
f = f.with_columns(pl.when(pl.col("vol_s") >= 200).then(pl.lit("v>=200")).when(pl.col("vol_s") >= 50).then(pl.lit("50-200")).otherwise(pl.lit("<50")).alias("vb"))
rows = []
for (sd, ld, dte, per, vb), g in f.filter(pl.col("sd").is_in([0.3, 0.35]) & pl.col("ld").is_in([0.05, 0.1]) & pl.col("dte_t").is_in([10, 14, 21])).group_by("sd", "ld", "dte_t", "per", "vb"):
    s = stats(g); rows.append(dict(sd=sd, ld=ld, dte=dte, per=per, vb=vb, n=s["n"], mean=s["mean"], sh=s["sh"], fl=s["full_loss"]))
print(pl.DataFrame(rows).pivot("vb", index=["sd", "ld", "dte", "per"], values=["n", "mean", "sh"]).sort("dte", "sd", "ld", "per"))
# 成交量和什么有关？
g = f.filter((pl.col("sd") == 0.3) & (pl.col("ld") == 0.1) & (pl.col("dte_t") == 14))
print(g.select(pl.corr(pl.col("vol_s").log1p(), c).alias(c) for c in ("ror", "vrp", "iv_atm", "rv20", "ret1", "ret5", "ma20", "rs_s", "credit_w")))
