"""#41 R31 要害检验：新方案对对照，按流、按 IS / OOS 拆已了结损益，列出回撤区间与两边逐日收益差最大的日子。
读 scripts/_cache/results 里 evaluate 存下的 FULL $25k 结果。在 IB2/ 下运行：python -B sellput/explore/r31/compare.py VS15M5 VS15"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402

CACHE = IB2 / "scripts" / "_cache" / "results"


def load(name):
    d = CACHE / f"{name}_FULL_25000"
    return pl.read_parquet(d / "equity.parquet"), pl.read_parquet(d / "trades.parquet")


def streams(name, trades):
    return (trades.with_columns(stream=pl.col("tag").str.replace(r"~.*", ""),
                                sample=pl.when(pl.col("opened").dt.date() <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")))
            .group_by("stream", "sample").agg(pl.len().alias(f"n_{name}"), pl.col("pnl").sum().round(0).alias(f"pnl_{name}")))


def drawdown(eq):
    col = [c for c in eq.columns if c != "date"][0]
    e = eq.with_columns(peak=pl.col(col).cum_max()).with_columns(dd=pl.col(col) / pl.col("peak") - 1)
    low = e.sort("dd").row(0, named=True)
    peak_day = e.filter((pl.col("date") <= low["date"]) & (pl.col(col) == low["peak"]))["date"].max()
    return peak_day, low["date"], low["dd"]


def main(new, base):
    pl.Config.set_tbl_rows(40)
    pl.Config.set_tbl_width_chars(200)
    (en, tn), (eb, tb) = load(new), load(base)
    s = streams(new, tn).join(streams(base, tb), on=["stream", "sample"], how="full", coalesce=True).fill_null(0)
    print(s.with_columns(diff=pl.col(f"pnl_{new}") - pl.col(f"pnl_{base}")).sort("stream", "sample"))
    for name, eq in ((new, en), (base, eb)):
        print(name, "max drawdown: peak %s → trough %s, %.1f%%" % (*drawdown(eq)[:2], 100 * drawdown(eq)[2]))
    col_n, col_b = [c for c in en.columns if c != "date"][0], [c for c in eb.columns if c != "date"][0]
    r = (en.select("date", pl.col(col_n).pct_change().alias("rn")).join(eb.select("date", pl.col(col_b).pct_change().alias("rb")), on="date")
         .with_columns(d=pl.col("rn") - pl.col("rb")))
    print("biggest lags:", r.sort("d").head(8))
    print("biggest leads:", r.sort("d", descending=True).head(8))


if __name__ == "__main__":
    main(*sys.argv[1:3])
