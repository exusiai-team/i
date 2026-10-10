"""E2：厚权利金是不是只在下跌趋势里失灵（issue #41 探索轮）。逐笔，候选成交同 e1_richness（VS15 六条流，组合定仓之前）。

开仓时已知的状态（都用开仓日前一交易日收盘为止的日线）：
  tr20  SPY 20 日涨跌
  dd60  SPY 距 60 日最高收盘的回撤（≤ 0）
  ma50  SPY 收盘 / 50 日均线 − 1
每条流内按 IS 均值方差标准化；合并回归 rr_z ~ cr_z + s_z + cr_z × s_z，按周聚类标准误。
单独的趋势过滤以前否过（200 日均线、趋势倾斜，见 README 试错表），这里只看交互项：下跌趋势里厚权利金是否反而更差。
另按流组拆：IWM 短持有（h ≤ 2）对 SPY 多天（h ≥ 5）。
用法（intraday 目录）：THETADATA_TIER=value python -B e2_trend.py → out/e2_reg.csv
"""
import collections
import os

os.environ["U_EXEC"] = "L"
import e1_richness as E  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

C, OUT = E.C, E.OUT
MULTI = ("spy_thu6_d40_w16", "spy_fri5_d20_w8")


def states() -> pl.DataFrame:
    d = C.yf_daily("SPY").select("date", "close").sort("date")
    d = d.with_columns(tr20=pl.col("close") / pl.col("close").shift(20) - 1,
                       dd60=pl.col("close") / pl.col("close").rolling_max(60) - 1,
                       ma50=pl.col("close") / pl.col("close").rolling_mean(50) - 1)
    return d.with_columns(pl.col("tr20", "dd60", "ma50").shift(1)).rename({"date": "t0"}).drop("close")   # 只用前一交易日为止


def zs(df: pl.DataFrame, cols) -> pl.DataFrame:
    st = df.filter(pl.col("seg") == "IS").group_by("stream").agg(
        *[pl.col(c).mean().alias(f"{c}_m") for c in cols], *[pl.col(c).std().alias(f"{c}_s") for c in cols])
    return df.join(st, on="stream").with_columns(*[((pl.col(c) - pl.col(f"{c}_m")) / pl.col(f"{c}_s")).alias(f"{c}_z") for c in cols])


def ols(g: pl.DataFrame, cols) -> dict:
    X = np.column_stack([np.ones(g.height)] + [g[c].to_numpy() for c in cols])
    y = g["rr_z"].to_numpy()
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    e = y - X @ b
    A = np.linalg.inv(X.T @ X)
    S = collections.defaultdict(lambda: np.zeros(X.shape[1]))
    for w, xi, ei in zip(g["t0"].dt.strftime("%G-%V").to_numpy(), X, e):
        S[w] += xi * ei
    M = sum(np.outer(v, v) for v in S.values())
    t = b / np.sqrt(np.diag(A @ M @ A))
    return {**{f"b_{c}": b[i + 1] for i, c in enumerate(cols)}, **{f"t_{c}": t[i + 1] for i, c in enumerate(cols)}}


if __name__ == "__main__":
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    df = E.trades().filter(pl.col("seg") != "FWD").join(states(), on="t0", how="left").drop_nulls(["tr20", "dd60", "ma50"])
    df = zs(df, ["cr", "rr", "tr20", "dd60", "ma50"])
    rows = []
    for grp, flt in (("all", pl.lit(True)), ("spy_multi", pl.col("stream").is_in(MULTI)), ("short", ~pl.col("stream").is_in(MULTI))):
        for seg in ("IS", "OOS"):
            g = df.filter(flt & (pl.col("seg") == seg))
            for s in ("tr20", "dd60", "ma50"):
                g2 = g.with_columns((pl.col("cr_z") * pl.col(f"{s}_z")).alias("x"))
                r = ols(g2, ["cr_z", f"{s}_z", "x"])
                rows.append(dict(group=grp, seg=seg, state=s, n=g.height, b_cr=r["b_cr_z"], t_cr=r["t_cr_z"], b_s=r[f"b_{s}_z"],
                                 t_s=r[f"t_{s}_z"], b_x=r["b_x"], t_x=r["t_x"]))
    out = pl.DataFrame(rows)
    out.write_csv(OUT / "e2_reg.csv")
    print(out.with_columns(pl.col(pl.Float64).round(3)))
    # 直观：SPY 多天流，IS 按 dd60 是否 < −5% 与 cr 高低（IS 中位）分四格
    m = df.filter(pl.col("stream").is_in(MULTI)).with_columns(
        down=pl.col("dd60") < -0.05, thick=pl.col("cr_z") > 0)
    print(m.group_by("seg", "down", "thick").agg(n=pl.len(), rr=pl.col("rr").mean(), p05=pl.col("rr").quantile(0.05),
                                                 win=(pl.col("rr") > 0).mean()).sort("seg", "down", "thick")
          .with_columns(pl.col(pl.Float64).round(4)))
