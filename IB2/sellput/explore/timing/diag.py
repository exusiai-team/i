"""专题二收尾诊断（市价单面板 trades_mkt_*，去掉限价成交的随机性）：
  1. 择时能挑的幅度 vs 周末风险：每个周五，盘内 12:00–15:30 各时刻收益率的极差（事后最好 − 最差）对比跨周的离散；
     周五盘内价格区间 vs 周五 13:30 → 周二收盘的涨跌（都按日 σ）
  2. 大亏周逐个：13:30 收益率、事后最好时刻能好多少、周末涨跌、开仓时的状态（回撤、离 put wall、净 gamma）、各政策的决定
  3. 盘前 / 13:30 的 gamma 特征能否在事前把大亏周挑出来：大亏周 vs 其余周的特征分布
在 IB2/ 下运行：python -B sellput/explore/timing/diag.py"""
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from yfdata import daily  # noqa: E402
from policy import RULES, table  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
pl.Config.set_tbl_rows(60).set_tbl_cols(30).set_tbl_width_chars(250)


def panel() -> pl.DataFrame:
    tr = pl.concat([pl.read_parquet(p).filter(pl.col("tag").str.contains("fri2"))
                    .select(pl.lit(p.stem.split("_")[-1]).alias("t"), pl.col("opened").dt.date().alias("d"),
                            (pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("ret"), "expiration")
                    for p in OUT.glob("trades_mkt_*.parquet")])
    return pl.read_parquet(OUT / "features.parquet").join(tr, on=["d", "t"], how="inner")


def main():
    x = panel()
    pm = x.filter(pl.col("t").is_between(pl.lit("1200"), pl.lit("1530")))
    day = pm.group_by("d").agg(pl.col("ret").max().alias("best"), pl.col("ret").min().alias("worst"),
                               pl.col("ret").filter(pl.col("t") == "1330").first().alias("r1330"),
                               pl.col("expiration").first(), pl.col("sd").first(),
                               pl.col("S").filter(pl.col("t") == "1330").first().alias("S1330"),
                               ((pl.col("S").max() / pl.col("S").min()).log() / pl.col("sd").first()).alias("fri_rng"))
    px = daily("IWM").select(pl.col("date").alias("expiration"), pl.col("close").alias("Ce"))
    day = day.join(px, on="expiration").with_columns(((pl.col("Ce") / pl.col("S1330")).log() / pl.col("sd")).alias("wkend"))
    print(f"1. {day.height} 个周五（12:00–15:30，市价单）")
    print(f"   当天择时极差（事后最好 − 最差）中位 {(day['best'] - day['worst']).median():.3f}、均值 {(day['best'] - day['worst']).mean():.3f}；"
          f"跨周 13:30 收益率标准差 {day['r1330'].std():.3f}")
    print(f"   周五 12:00–15:30 价格区间中位 {day['fri_rng'].median():.2f} 日σ；13:30 → 周二收盘 |涨跌| 中位 {day['wkend'].abs().median():.2f} 日σ，"
          f"最差 {day['wkend'].min():.2f} 日σ")
    big = day.filter(pl.col("r1330") < -0.3).sort("d")
    plans = {n: table(n) for n in RULES}
    f1330 = x.filter(pl.col("t") == "1330").select("d", "dd_hi", "z_open", "d_pw", "d_flip", "gex_n")
    rows = []
    for r in big.join(f1330, on="d").iter_rows(named=True):
        row = dict(d=r["d"], r1330=round(r["r1330"], 2), best=round(r["best"], 2), worst=round(r["worst"], 2),
                   fri_rng=round(r["fri_rng"], 2), wkend=round(r["wkend"], 2),
                   dd_hi=round(r["dd_hi"], 2), d_pw=round(r["d_pw"], 2) if r["d_pw"] is not None else None,
                   gex_n=round(r["gex_n"], 2))
        for n in ("BNC", "WALL", "BW"):
            t = plans[n].get(r["d"])
            hit = x.filter((pl.col("d") == r["d"]) & (pl.col("t") == t))["ret"] if t else None
            row[n] = "跳过" if t is None else f"{t}:{hit[0]:.2f}" if hit is not None and len(hit) else f"{t}:—"
        rows.append(row)
    print("\n2. 13:30 亏损 > 30% 风险的周（收益率 = 损益 / 最大亏损；wkend = 13:30 → 周二收盘，日σ）")
    print(pl.DataFrame(rows))
    print("\n3. 事前特征：大亏周 vs 其余周（13:30 的值，中位数）")
    lab = day.join(f1330, on="d").with_columns((pl.col("r1330") < -0.3).alias("big"))
    print(lab.group_by("big").agg(pl.len(), *[pl.col(c).median().round(2) for c in ("dd_hi", "z_open", "d_pw", "d_flip", "gex_n", "fri_rng")]))
    # 用其余周的分布定位：大亏周的特征落在其余周的第几百分位
    rest = lab.filter(~pl.col("big"))
    print("   大亏周各特征在其余周里的百分位：")
    for r in lab.filter(pl.col("big")).iter_rows(named=True):
        print("   ", r["d"], {c: f"{(rest[c].drop_nulls() < r[c]).mean():.0%}" if r[c] is not None else None
                             for c in ("dd_hi", "d_pw", "d_flip", "gex_n")})


if __name__ == "__main__":
    main()
