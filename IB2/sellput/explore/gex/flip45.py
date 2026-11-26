"""#121 第4轮 H6 深挖③：flip 的定义扰动——改用到期 ≤ 45 天的链（chain_IWM）重算周五 13:30 的正 / 负 gamma，输出 out/futu_fri45.parquet，
engine.py 设 GEXTAB=45 时用它（变体 GXP 同规则）。在 IB2/ 下运行：uv run python -B sellput/explore/gex/flip45.py"""
import sys
from datetime import date
from pathlib import Path
import numpy as np
import polars as pl
sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT  # noqa: E402
from futu import at, profile  # noqa: E402
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402

F = pl.read_parquet(OUT / "futu_fri.parquet")
ch = pl.read_parquet(OUT / "chain_IWM.parquet")
chd = {k[0]: g for k, g in ch.group_by(["d"])}
px = daily("IWM").select("date", "close").sort("date"); dts, cl = px["date"].to_list(), px["close"].to_numpy()
rows = []
for r in F.iter_rows(named=True):
    d = r["d"]
    if d not in chd or r.get("S810") is None:
        continue
    S, curve, flip, pw, cw = profile(chd[d], d, float(cl[dts.index(d) - 1]))
    rows.append(dict(d=d, flip45=flip, P45=bool(at(S, curve, r["S810"]) > 0)))
X = F.join(pl.DataFrame(rows), on="d", how="left").with_columns(pl.col("P45").alias("P810_120"))
print("正 gamma 占比 120 天 / 45 天：", round(float(F["P810"].mean()), 3), round(float(X["P45"].mean()), 3),
      "；两种判定一致的比例", round(float((X["P45"] == X["P810"]).mean()), 3))
print(X.filter(pl.col("d").is_in([date(2023, 1, 27), date(2023, 2, 3), date(2023, 3, 3), date(2023, 11, 3), date(2026, 8, 14)]))
      .select("d", "S810", "flip", "P810", "flip45", "P45"))
X.with_columns(pl.col("P45").alias("P810")).drop("P810_120").write_parquet(OUT / "futu_fri45.parquet")
