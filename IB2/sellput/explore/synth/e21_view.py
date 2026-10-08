"""e21 前沿：每个 信号×结构 在回撤 ≈ 目标 时能拿到的 CAGR（仓位线性插值），spread vs CSP 同回撤对比。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
import numpy as np
import polars as pl
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
pl.Config(tbl_rows=200, tbl_cols=30, tbl_width_chars=250, tbl_hide_column_data_types=True, tbl_hide_dataframe_shape=True)

t = sys.argv[1]; k = sys.argv[2] if len(sys.argv) > 2 else "1.1"
r = pl.read_parquet(HERE / f"e21_{t}_k{k}.parquet")
out = []
for (sg, st), g in r.group_by(["sig", "struct"]):
    g = g.sort("dd", descending=True)            # dd 从浅到深
    dd, cg, sh = -g["dd"].to_numpy(), g["cagr"].to_numpy(), g["sh"].to_numpy()
    row = dict(sig=sg, struct=st, sh=float(np.median(sh)), rounds_yr=float(g["rounds_yr"].median()))
    for tgt in (0.20, 0.30, 0.40):
        row[f"cagr@dd{int(tgt*100)}"] = float(np.interp(tgt, dd, cg, left=np.nan, right=np.nan)) if dd.min() <= tgt else np.nan
    out.append(row)
print(pl.DataFrame(out).sort("cagr@dd30", descending=True, nulls_last=True))
