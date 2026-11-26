"""专题二：周五流（iwm_fri2）面板 = sweep.py 各时刻的引擎成交 × features.py 的状态。
  ret   每笔收益率 = pnl / (每组最大亏损 × 张数)；张数随净值路径不同，收益率不随（限价成交与否也与张数无关）
  拆两件事：
  A. 日内择时（同一个周五里几点开更好）：ret、特征都减去当天各时刻的均值后再看，排除"哪天开"的影响
  B. 整天跳过：盘前 / 某个决策时刻的状态 → 当天平均 ret
  IS / OOS 按 spec 窗口分开报。在 IB2/ 下运行：python -B sellput/explore/timing/panel.py"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
FEATS = ["z_open", "z_prev", "z_vwap", "dd_hi", "up_lo", "pos", "z_30", "d_pw", "d_cw", "d_flip", "gex_n"]
pl.Config.set_tbl_rows(80).set_tbl_cols(20).set_tbl_width_chars(220)


def panel() -> pl.DataFrame:
    tr = pl.concat([pl.read_parquet(p).filter(pl.col("tag").str.contains("fri2"))
                    .select(pl.lit(p.stem.split("_")[1]).alias("t"), pl.col("opened").dt.date().alias("d"),
                            (pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("ret"),
                            pl.col("legs").str.extract(r"P([\d.]+);").cast(pl.Float64).alias("Ks"))
                    for p in OUT.glob("trades_[0-9]*.parquet")])
    f = pl.read_parquet(OUT / "features.parquet")
    x = f.join(tr, on=["d", "t"], how="left").with_columns(pl.col("ret").is_not_null().alias("filled"))
    x = x.with_columns(((pl.col("Ks") / pl.col("pwall")).log() / pl.col("sd")).alias("ks_pw"),
                       pl.when(pl.col("d") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")).alias("seg"))
    return x


def within(x: pl.DataFrame) -> pl.DataFrame:
    y = x.filter(pl.col("filled"))
    return y.with_columns([(pl.col(c) - pl.col(c).mean().over("d")).alias(c) for c in FEATS + ["ret", "ks_pw"]])


def spearman(df: pl.DataFrame, cols, y="ret") -> pl.DataFrame:
    rows = []
    for s in ("IS", "OOS", "ALL"):
        d = df if s == "ALL" else df.filter(pl.col("seg") == s)
        rows.append({"seg": s, "n": d.height,
                     **{c: round(d.select(pl.corr(c, y, method="spearman")).item() or 0, 3) for c in cols}})
    return pl.DataFrame(rows)


def bins(df: pl.DataFrame, c: str, edges) -> pl.DataFrame:
    return (df.with_columns(pl.col(c).cut(edges).alias("bin"))
            .group_by("seg", "bin").agg(pl.len().alias("n"), pl.col("ret").mean().round(4).alias("mean"),
                                        (pl.col("ret") < -0.5).mean().round(3).alias("big_loss"))
            .sort("seg", "bin"))


def main():
    x = panel()
    print(f"{x['d'].n_unique()} 个周五 × {x['t'].n_unique()} 个时刻；成交率 {x['filled'].mean():.1%}")
    print("\n各时刻：平均每笔收益率 / 大亏（< −50%）率 / 成交率")
    print(x.group_by("t").agg(pl.col("ret").mean().round(4).alias("mean"), (pl.col("ret") < -0.5).sum().alias("n_big"),
                              pl.col("filled").mean().round(3).alias("fill")).sort("t").transpose(include_header=True))
    w = within(x)
    print("\nA. 日内择时（当天去均值）：特征 vs ret 的 Spearman")
    print(spearman(w, FEATS[:7] + ["d_pw", "ks_pw"]))
    for c, e in (("dd_hi", [-2, -1, -0.5, -0.2]), ("z_open", [-1.5, -0.75, 0, 0.75]), ("d_pw", [-0.5, 0, 0.5, 1])):
        print(f"\n  {c}（原值分箱，ret 为当天去均值）")
        raw = x.filter(pl.col("filled")).select("d", "t", c).rename({c: "raw"})
        print(bins(w.join(raw, on=["d", "t"]).drop(c).rename({"raw": c}), c, e))
    print("\nB. 整天：13:30 的状态 / 盘前持仓量 vs 当天各时刻平均 ret")
    day = (x.filter(pl.col("filled")).group_by("d", "seg").agg(pl.col("ret").mean().alias("ret"), pl.col("ret").min().alias("worst"))
           .join(x.filter(pl.col("t") == "1330").select("d", *FEATS), on="d"))
    print(spearman(day, FEATS))
    for c, e in (("gex_n", [-0.4, -0.2, 0]), ("d_pw", [0, 0.5, 1, 2]), ("d_flip", [-1, 0, 1])):
        print(f"\n  {c}")
        print(bins(day, c, e))
    x.write_parquet(OUT / "panel.parquet")


if __name__ == "__main__":
    main()
