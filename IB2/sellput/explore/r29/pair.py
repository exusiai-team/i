"""#41 第29轮诊断（记录 66 事先登记要报的）：同一个周五开的周二（iwm_fri2）、周三（iwm_fri3）两半，逐周的每单位风险收益 r = pnl / risk。
- 两半同一周的相关、虧损周重叠（两半都亏 / 只有一半亏）；按 2024-04-23（IWM 周二到期挂牌）前后分开；
- OOS 四笔大亏那几周两半各怎样；
- 两档各流按段的盈亏、亏损笔数与金额（拆增量来自哪里）。只读回测结果，不改策略。

用法（IB2/ 下，两档的 FULL_25000 结果已在 scripts/_cache/results/）：python -B sellput/explore/r29/pair.py VS15W50 VS15"""
import sys
from datetime import date
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import CACHE  # noqa: E402

TUE_LISTED = date(2024, 4, 23)
BIG = (date(2026, 5, 15), date(2026, 8, 14), date(2026, 8, 28), date(2026, 9, 11))     # 记录 58 / 64 的 OOS 四笔大亏（开仓周五）


def trades(name, cap=25000):
    t = pl.read_parquet(CACHE / f"{name}_FULL_{cap}" / "trades.parquet")
    return t.with_columns(d=pl.col("opened").dt.date(), stream=pl.col("tag").str.split("~").list.first(),
                          r=pl.col("pnl") / pl.col("risk"),
                          seg=pl.when(pl.col("opened").dt.date() <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")),
                          era=pl.when(pl.col("opened").dt.date() < TUE_LISTED).then(pl.lit("pre")).otherwise(pl.lit("post")))


def main(new="VS15W50", base="VS15"):
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(200)
    a, b = trades(new), trades(base)
    tue = a.filter(pl.col("stream") == "iwm_fri2_d25_w2").select("d", "era", "seg", r_tue="r", tag_tue="tag", x_tue="exit")
    wed = a.filter(pl.col("stream") == "iwm_fri3_d25_w2").select("d", r_wed="r", tag_wed="tag", x_wed="exit")
    w = tue.join(wed, on="d", how="full", coalesce=True).sort("d")
    both = w.drop_nulls(["r_tue", "r_wed"])
    print(f"## {new}：同一周五两半都开的 {both.height} 周（只开周二 {w.filter(pl.col('r_wed').is_null()).height}，"
          f"只开周三 {w.filter(pl.col('r_tue').is_null()).height}）")
    print(both.group_by("seg").agg(n=pl.len(), corr=pl.corr("r_tue", "r_wed"),
                                    both_lose=((pl.col("r_tue") < 0) & (pl.col("r_wed") < 0)).sum(),
                                    tue_only=((pl.col("r_tue") < 0) & (pl.col("r_wed") >= 0)).sum(),
                                    wed_only=((pl.col("r_tue") >= 0) & (pl.col("r_wed") < 0)).sum(),
                                    r_tue=pl.col("r_tue").sum(), r_wed=pl.col("r_wed").sum()).sort("seg"))
    print("两半都开、任一半每单位亏 > 20% 的周：")
    print(both.filter((pl.col("r_tue") < -0.2) | (pl.col("r_wed") < -0.2)).select("d", "seg", "r_tue", "x_tue", "r_wed", "x_wed"))
    print("OOS 四笔大亏那几周：")
    print(w.filter(pl.col("d").is_in(BIG)).select("d", "r_tue", "x_tue", "r_wed", "x_wed"))
    print(f"\n## 各流盈亏：{new} vs {base}（$25k 全段，按段）")
    agg = [pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"), (pl.col("pnl") < 0).sum().alias("lose_n"),
           pl.col("pnl").filter(pl.col("pnl") < 0).sum().round(0).alias("lose_sum")]
    for nm, t in ((new, a), (base, b)):
        print(nm)
        print(t.group_by("stream", "era").agg(agg).sort("stream", "era"))
        print(t.group_by("seg").agg(agg).sort("seg"))
    w.write_parquet(Path(__file__).parent / "out" / f"pair_{new}.parquet")


if __name__ == "__main__":
    main(*sys.argv[1:])
