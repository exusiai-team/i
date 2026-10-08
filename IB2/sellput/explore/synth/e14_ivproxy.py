"""IV 代理：真实 7 天 ATM put IV（2023-06 起）对 VXN、标的已实现波动率回归，看拟合度与 VRP 排序一致性。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import numpy as np
from _base import *
from _yf import yf_close
vxn = yf_close("^VXN").select("date", (pl.col("close") / 100).alias("vxn"))
ndx = yf_close("QQQ").select("date", pl.col("close").alias("qqq"))
sox = yf_close("^SOX").select("date", pl.col("close").alias("sox"))
for t, end in (("SOXL", date(2026, 9, 24)), ("TQQQ", date(2026, 8, 31))):
    daily, q, feats, ch = load_local(t, end=end)
    y = yf_close(t).select("date", pl.col("close").alias("yc"))
    d = (y.join(vxn, on="date").join(ndx, on="date").join(sox, on="date").sort("date")
         .with_columns(*(pl.col(c).log().diff().rolling_std(n).mul(np.sqrt(252)).alias(f"rv{n}_{c}") for c in ("yc", "qqq", "sox") for n in (20, 60))))
    d = d.join(feats.select("date", "iv_atm", "vrp", "rv20"), on="date", how="inner").drop_nulls()
    Y = np.log(d["iv_atm"].to_numpy())
    cands = {"vxn": ["vxn"], "vxn+rv20": ["vxn", "rv20_yc"], "vxn+rv20+rv60": ["vxn", "rv20_yc", "rv60_yc"],
             "vxn*soxratio": ["vxn", "rv60_sox", "rv60_qqq"]}
    for name, cols in cands.items():
        X = np.column_stack([np.ones(len(Y))] + [np.log(d[c].to_numpy()) for c in cols])
        b, *_ = np.linalg.lstsq(X, Y, rcond=None)
        pred = np.exp(X @ b)
        r2 = 1 - ((Y - np.log(pred)) ** 2).sum() / ((Y - Y.mean()) ** 2).sum()
        vrp_hat = pred - d["rv20_yc"].to_numpy()
        c = np.corrcoef(vrp_hat, d["vrp"].to_numpy())[0, 1]
        agree = ((vrp_hat >= 0.15) == (d["vrp"].to_numpy() >= 0.15)).mean()
        print(f"{t} {name:15s} R2 {r2:.3f}  corr(vrp_hat, vrp) {c:.3f}  agree@0.15 {agree:.3f}  coef {np.round(b, 3)}")
    # 简单比例：iv ≈ k * vxn
    k = np.median(d["iv_atm"] / d["vxn"]); print(t, "median iv/vxn", round(float(k), 3), "rv20 corr yf vs ours", np.corrcoef(d["rv20_yc"], d["rv20"])[0, 1])
