"""full.py 的汇总：各组 Δ × 宽度 透视表。硬规矩只看 FULL 年化 / 回撤 / Calmar（不含换回 10 天），对照 = Δ0.25 / 宽 2%。
在 IB2/ 下运行：python -B sellput/explore/legs/analyze_full.py"""
from pathlib import Path

import polars as pl

OUT = Path(__file__).resolve().parent / "out"


def piv(f: pl.DataFrame, col: str, sc=100, nd=1) -> pl.DataFrame:
    return (f.with_columns((pl.col(col) * sc).round(nd).alias("v"), (pl.col("width") * 100).cast(pl.Utf8).alias("w%"))
            .pivot(on="w%", index="delta", values="v").sort("delta"))


def gate(f: pl.DataFrame) -> pl.DataFrame:
    b = f.filter((pl.col("delta") == 0.25) & (pl.col("width") == 0.02)).row(0, named=True)
    ok = (pl.col("full_cagr") > b["full_cagr"]) & ((pl.col("full_mdd") >= b["full_mdd"]) | (pl.col("full_calmar") > b["full_calmar"]))
    return f.with_columns(pl.when(ok).then(pl.lit("进步")).otherwise(pl.lit("")).alias("g"),
                          (pl.col("width") * 100).cast(pl.Utf8).alias("w%")).pivot(on="w%", index="delta", values="g").sort("delta")


def main():
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_hide_dataframe_shape(True)
    pl.Config.set_tbl_hide_column_data_types(True)
    for g in ("fri2", "mon1", "alt"):
        f = pl.read_parquet(OUT / f"full_{g}.parquet")
        print(f"\n######## {g}")
        cols = [("full_cagr", "FULL 年化 %"), ("full_mdd", "FULL 回撤 %"), ("full_calmar", "FULL Calmar", 1, 2),
                ("listed_cagr", "挂牌起 年化 %"), ("listed_mdd", "挂牌起 回撤 %"),
                ("is_calmar", "IS Calmar", 1, 2), ("oos_cagr", "OOS 年化 %"), ("oos_mdd", "OOS 回撤 %"), ("n", "成交笔数", 1, 0),
                ("f0828", "2026-08-28 那笔 $k（空 = 没成交）", 0.001, 1),
                ("adj_full_cagr", "去掉 08-28 FULL 年化 %"), ("adj_full_mdd", "去掉 08-28 FULL 回撤 %"),
                ("adj_full_calmar", "去掉 08-28 FULL Calmar", 1, 2)]
        cols += [("drop3", "同跌 3% %"), ("drop12", "同跌 12% %")] if g != "alt" else \
            [("y2022_cagr", "2022 年化 %"), ("y2022_mdd", "2022 回撤 %")]
        for c in cols:
            col, title, *rest = c
            print(f"-- {title}")
            print(piv(f, col, *rest))
        print("-- 硬规矩（FULL，对 Δ0.25 / 宽 2%）")
        print(gate(f))


if __name__ == "__main__":
    main()
