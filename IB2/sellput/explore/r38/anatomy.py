"""#41 R38：放宽平静时小跌上限（cap_vol）对照原档——按流 × 波动分段 × IS / OOS 拆已了结损益与张数（读 scripts/_cache/results，先 run 两档）。
分段按开仓前一交易日 IWM、SPY 20 日已实现波动的平均（与 weekday._realized_vol 同口径）：平静 < τ / 1.25、中间、高 ≥ τ。
在 IB2/ 下运行：python -B sellput/explore/r38/anatomy.py 新档 对照"""
import math
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402

R = IB2 / "scripts" / "_cache" / "results"
TAU = 0.1763


def rv() -> pl.DataFrame:
    """开仓日 → 前一交易日的 IWM、SPY 20 日已实现波动平均。"""
    def one(t):
        d = pl.read_parquet(IB2 / "data" / "yf" / f"{t}.parquet").select(pl.col("date").cast(pl.Date), "close").sort("date")
        return d.with_columns(r=pl.col("close").log().diff().rolling_std(20) * math.sqrt(252)).select("date", pl.col("r").alias(t))
    g = one("IWM").join(one("SPY"), on="date").with_columns(rv=(pl.col("IWM") + pl.col("SPY")) / 2)
    return g.with_columns(d=pl.col("date").shift(-1)).drop_nulls().select("d", "rv")


def trades(name: str, g: pl.DataFrame) -> pl.DataFrame:
    t = pl.read_parquet(R / f"{name}_FULL_25000" / "trades.parquet").with_columns(d=pl.col("opened").dt.date())
    return t.join(g, on="d", how="left").with_columns(
        reg=pl.when(pl.col("rv") < TAU / 1.25).then(pl.lit("a 平静")).when(pl.col("rv") < TAU).then(pl.lit("b 中间")).otherwise(pl.lit("c 高")),
        sample=pl.when(pl.col("d") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")))


def main():
    new, base = sys.argv[1:3]
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_width_chars(220)
    g = rv()
    a, b = trades(new, g), trades(base, g)
    key = ["sample", "tag", "reg"]
    agg = lambda x: x.group_by(key).agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"), pl.col("qty").mean().round(1).alias("qty"))  # noqa: E731
    out = agg(a).join(agg(b), on=key, how="full", coalesce=True, suffix="_base").with_columns(d_pnl=(pl.col("pnl").fill_null(0) - pl.col("pnl_base").fill_null(0)).round(0))
    print(f"== {new} − {base}：按流 × 波动分段（已了结损益 $、平均张数）")
    print(out.sort(key))
    print("== 两档损益差最大的 10 笔（同一流同一开仓日）")
    j = a.select("tag", "d", "reg", "qty", "pnl").join(b.select("tag", "d", "qty", "pnl"), on=["tag", "d"], how="full", coalesce=True, suffix="_base")
    j = j.with_columns(diff=(pl.col("pnl").fill_null(0) - pl.col("pnl_base").fill_null(0)).round(0))
    print(pl.concat([j.sort("diff").head(10), j.sort("diff", descending=True).head(10)]))


if __name__ == "__main__":
    main()
