"""#41 R37：VS15M5XRS3IM1W2FB 对 VS15M5XRS3IM1W2 的逐笔账——回撤段、替身流逐年、挂牌前各流（读 scripts/_cache/results，先 run 两档）。
在 IB2/ 下运行：python -B sellput/explore/r37/ledger_fb.py [新档] [对照]"""
import sys
from datetime import date
from pathlib import Path

import polars as pl

R = Path(__file__).resolve().parents[3] / "scripts" / "_cache" / "results"
TUE = date(2024, 4, 19)


def load(name):
    e = pl.read_parquet(R / f"{name}_FULL_25000" / "equity.parquet").with_columns(pk=pl.col("equity").cum_max())
    e = e.with_columns(dd=pl.col("equity") / pl.col("pk") - 1)
    t = pl.read_parquet(R / f"{name}_FULL_25000" / "trades.parquet").with_columns(yr=pl.col("opened").dt.year(), d=pl.col("opened").dt.date())
    return e, t


def main():
    new, base = (sys.argv[1:3] + ["VS15M5XRS3IM1W2FB", "VS15M5XRS3IM1W2"][len(sys.argv) - 1:])[:2]
    pl.Config.set_tbl_rows(40)
    pl.Config.set_tbl_width_chars(200)
    e, t = load(new)
    e0, t0 = load(base)
    i = e["dd"].arg_min()
    pk = e.filter(pl.col("date") <= e["date"][i], pl.col("equity") == pl.col("pk"))["date"][-1]
    print(f"{new} 最大回撤 {e['dd'][i]:.1%}：{pk} → {e['date'][i]}")
    print("回撤段内平仓的单：")
    print(t.filter(pl.col("closed").dt.date() > pk, pl.col("closed").dt.date() <= e["date"][i])
          .select("tag", "d", "expiration", "qty", "pnl", "exit").sort("d"))
    print("逐年末权益 / 年内最大回撤：")
    y = lambda x: x.group_by(pl.col("date").dt.year().alias("yr")).agg(pl.col("equity").last().round(0), pl.col("dd").min().round(3))  # noqa: E731
    print(y(e).join(y(e0), on="yr", suffix="_base").sort("yr"))
    alt = [n for n in t["tag"].unique() if n not in set(t0["tag"].unique())]
    f = t.filter(pl.col("tag").is_in(alt))
    print(f"替身流 {alt} 逐年：")
    print(f.group_by("yr").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"), pl.col("qty").mean().round(1).alias("qty"),
                               (pl.col("pnl") > 0).mean().round(2).alias("win")).sort("yr"))
    print("替身流最大亏损 10 笔：")
    print(f.sort("pnl").head(10).select("d", "expiration", "qty", "pnl", "exit"))
    print("挂牌前各流（新 / 对照）：")
    g = lambda x: x.filter(pl.col("d") < TUE).group_by("tag").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"))  # noqa: E731
    print(g(t).join(g(t0), on="tag", how="full", suffix="_base").sort("tag"))


if __name__ == "__main__":
    main()
