"""#41 第28轮诊断：到期日盘中条件单（xstop）触发的单，逐笔对照原档（同一笔开仓、同样的腿）抱到底会怎样。
每笔按每组（1 张价差）的盈亏比较，免得两档张数不同（权益路径不同）混进来。只读，不改策略。

用法（IB2/ 下，两档的 FULL_25000 结果已在 scripts/_cache/results/）：python -B sellput/explore/r28/xstop.py VS15XE VS15"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import CACHE  # noqa: E402


def per_unit(t):
    return t.with_columns(u=pl.col("pnl") / pl.col("qty"), d=pl.col("opened").dt.date())


def main(new="VS15XE", base="VS15", cap=25000):
    a = per_unit(pl.read_parquet(CACHE / f"{new}_FULL_{cap}" / "trades.parquet"))
    b = per_unit(pl.read_parquet(CACHE / f"{base}_FULL_{cap}" / "trades.parquet"))
    x = a.filter(pl.col("exit") == "xstop").join(b.select("tag", "opened", "legs", u_base="u", exit_base="exit", qty_base="qty"),
                                              on=["tag", "opened", "legs"], how="left")
    x = x.with_columns(seg=pl.when(pl.col("d") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")),
                       saved=(pl.col("u") - pl.col("u_base")))
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_cols(20)
    print(x.select("tag", "d", "closed", "qty", "u", "u_base", "exit_base", "saved").sort("d"))
    print(x.group_by("tag", "seg").agg(pl.len().alias("n"), (pl.col("saved") < 0).sum().alias("worse"),
                                       pl.col("u").sum().alias("u_xstop"), pl.col("u_base").sum().alias("u_hold"),
                                       pl.col("saved").sum()).sort("tag", "seg"))
    x.write_parquet(Path(__file__).parent / "out" / f"xstop_{new}.parquet")


if __name__ == "__main__":
    main(*sys.argv[1:])
