"""专题二第 1 步的拆解：sweep.py 各时刻的逐笔 → 周 × 时刻矩阵（每笔 pnl / 风险，周五流、周一流分开），
找出各时刻回撤的来源周、13:30 躲开了哪些周（没成交 / 没开）。在 IB2/ 下运行：python -B sellput/explore/timing/anatomy.py"""
from pathlib import Path

import polars as pl

OUT = Path(__file__).resolve().parent / "out"
pl.Config.set_tbl_rows(60).set_tbl_cols(30).set_tbl_width_chars(250).set_fmt_float("full")


def load() -> pl.DataFrame:
    fs = []
    for p in sorted(OUT.glob("trades_[0-9]*.parquet")):
        t = p.stem.split("_")[1]
        d = pl.read_parquet(p)
        fs.append(d.select(pl.lit(t).alias("t"), pl.col("opened").cast(pl.Date).alias("d"),
                           pl.col("tag").str.slice(4, 4).alias("s"), "pnl", "risk", "exit"))
    return pl.concat(fs).with_columns((pl.col("pnl") / pl.col("risk")).alias("r"))


def main():
    x = load()
    # 每个时刻最大的 8 笔亏损（美元）
    worst = x.sort("pnl").group_by("t", maintain_order=True).head(6).sort("t", "pnl")
    print(worst.select("t", "d", "s", pl.col("pnl").round(0), pl.col("r").round(3), "exit"))
    # 周五流：每周 × 时刻的每笔收益率（空 = 没开 / 没成交）
    f = x.filter(pl.col("s") == "fri2").pivot(on="t", index="d", values="r").sort("d")
    bad = f.filter(pl.any_horizontal(pl.exclude("d") < -0.5))
    print("\n周五流：任一时刻亏 > 50% 风险的周（r = pnl / 每组最大亏损）")
    print(bad.with_columns(pl.exclude("d").round(2)))
    m = x.filter(pl.col("s") == "mon1").pivot(on="t", index="d", values="r").sort("d")
    print("\n周一流：任一时刻亏 > 50% 风险的周")
    print(m.filter(pl.any_horizontal(pl.exclude("d") < -0.5)).with_columns(pl.exclude("d").round(2)))
    # 每笔收益率的均值（同一组周：各时刻都开了的周五）
    both = f.drop_nulls()
    print(f"\n周五流各时刻都成交的 {both.height} 周，每笔平均收益率 / 胜率：")
    print(both.select([pl.col(c).mean().round(4).alias(c) for c in both.columns if c != "d"]))
    print(both.select([(pl.col(c) > 0).mean().round(3).alias(c) for c in both.columns if c != "d"]))


if __name__ == "__main__":
    main()
