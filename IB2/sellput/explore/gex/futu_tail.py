"""#121 第4轮 H5-D 稳健性：周五 13:30 价格在 Gamma Flip 下方（负 gamma）的持有期尾部，是不是只是近期下跌 / 高波动的翻版？
控制 RV20、RV60、20 日涨跌、VIX（都截至前一交易日）；IWMWG60 的 RV60 < 26% 门槛内单独看；IS / OOS 分开。
依赖 futu.py 先跑出 out/futu_fri.parquet。在 IB2/ 下运行：uv run python -B sellput/explore/gex/futu_tail.py"""
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, ols_cluster  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

D = pl.read_parquet(Path(OUT) / "futu_fri.parquet").filter(pl.col("P810").is_not_null() & pl.col("hold").is_not_null())
px = daily("IWM").select("date", "close").sort("date")
dts, cl = px["date"].to_list(), px["close"].to_numpy()
vix = dict(daily("^VIX").select("date", "close").iter_rows())
rows = []
for r in D.iter_rows(named=True):
    i = dts.index(r["d"])
    lr = np.diff(np.log(cl[i - 61:i]))
    rows.append(dict(d=r["d"], rv20=float(lr[-20:].std(ddof=1) * math.sqrt(252)), rv60=float(lr.std(ddof=1) * math.sqrt(252)),
                     r20=math.log(cl[i - 1] / cl[i - 21]), vix=vix.get(dts[i - 1]),
                     dflip=math.log(r["S810"] / r["flip"]) / r["sd"] if r["flip"] else None))
D = D.join(pl.DataFrame(rows), on="d").with_columns((~pl.col("P810")).cast(pl.Float64).alias("neg"),
                                                    (pl.col("hold") < -1.5).cast(pl.Float64).alias("tail"))
p = pl.read_parquet(IB2 / "sellput/explore/timing/out/p2_1330.parquet").select("d", "ret")
D = D.join(p, on="d", how="left")


def fit(s, y, cols, lab):
    s = s.drop_nulls(cols + [y])
    X = np.column_stack([s[c].to_numpy() for c in cols])
    bt, tt = ols_cluster(s[y].to_numpy(), X, [np.array([k]) for k in range(s.height)])
    print(f"  {lab:22s} n {s.height:3d}  " + "  ".join(f"{c} {bt[k + 1]:+.3f}（t {tt[k + 1]:+.2f}）" for k, c in enumerate(cols)))


CTRL = ["neg", "rv20", "rv60", "r20", "vix"]
for nm, s in (("2020 起全部周五", D), ("RV60 < 26%（IWMWG60 门槛内）", D.filter(pl.col("rv60") < 0.26)),
              ("IS", D.filter(pl.col("d") <= spec.IS_END)), ("OOS", D.filter(pl.col("d") > spec.IS_END)),
              ("2020-2023", D.filter(pl.col("d").dt.year() <= 2023)), ("2024 起", D.filter(pl.col("d").dt.year() >= 2024))):
    print(f"\n== {nm}：{s.height} 周，负 gamma {int(s['neg'].sum())} 周；尾部（< −1.5σ）率 负 {s.filter(pl.col('neg') == 1)['tail'].mean():.3f} / 正 {s.filter(pl.col('neg') == 0)['tail'].mean():.3f}")
    fit(s, "tail", ["neg"], "tail ~ neg")
    fit(s, "tail", CTRL, "tail ~ neg + 控制")
    fit(s, "hold", CTRL, "hold ~ neg + 控制")
    fit(s, "ret", CTRL, "期权 ret ~ neg + 控制")
print("\n相关：", D.select(*[pl.corr("neg", c).round(2).alias(c) for c in ("rv20", "rv60", "r20", "vix")]).row(0, named=True))
print("\ndflip（13:30 离 flip，日 σ）分五档：")
print(D.drop_nulls("dflip").with_columns(pl.col("dflip").qcut(5, labels=[str(k) for k in range(5)]).alias("q"))
      .group_by("q").agg(pl.len().alias("n"), pl.col("dflip").mean().round(2), pl.col("tail").mean().round(3), pl.col("hold").quantile(0.05).round(2).alias("p5"),
                         pl.col("ret").mean().round(4), pl.col("ret").quantile(0.05).round(3).alias("ret_p5")).sort("q"))
print("\n期权大亏（ret < −0.3）：")
print(D.filter(pl.col("ret") < -0.3).select("d", "dflip", "neg", "rv60", "vix", "hold", "ret").sort("d"))
