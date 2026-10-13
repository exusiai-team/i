"""#41 R37 附：周二到周四空着的尾部预算——IWM 平日开仓位每单位实际预算收多少（只研究）。
测法同 budget_unit.py；结构一律照搬 iwm_fri2 的 Δ0.25 / 宽 2%（不在结果上挑）。持有到期、不看门槛。
各开仓位从 IWM 该到期星期几挂牌起算（周三 2021-10、周二 / 周四 2024-04，周五一直有）。
在 IB2/ 下运行：python -B sellput/explore/r37/midweek.py"""
import math
import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from budget_unit import OUT, one  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.plugin import registry  # noqa: E402

D, W = 0.25, 0.02
FLOWS = (("iwm_tue1", 1, 1, date(2021, 10, 12)), ("iwm_tue2", 1, 2, date(2024, 4, 23)),
         ("iwm_wed1", 2, 1, date(2024, 4, 24)), ("iwm_wed2", 2, 2, date(2020, 12, 1)),
         ("iwm_thu1", 3, 1, date(2020, 12, 1)))


def main():
    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(260)
    st = registry.get("VS15")
    market = load_market([st])
    cal = market.days()
    frames = []
    for name, wd, h, start in FLOWS:
        rows = [r for i, d in enumerate(cal) if d.weekday() == wd and d >= start and 0 < i and i + h < len(cal)
                and (r := one(market, st, cal, i, "IWM", wd, h, D, W)) is not None]
        frames.append(pl.DataFrame(rows).with_columns(pl.lit(name).alias("s")))
        frames[-1].write_csv(OUT / f"mw_{name}.csv")
    f = pl.concat(frames).with_columns(r=pl.col("pnl") / pl.col("budget") * 100, rr=pl.col("residual") / pl.col("budget") * 100,
                                       grp=pl.when(pl.col("opened").dt.year() == 2022).then(pl.lit("2022"))
                                       .otherwise(pl.col("sample")))
    agg = [pl.len().alias("n"), pl.col("otm").mean().round(4).alias("otm"), (pl.col("credit") / pl.col("width")).mean().round(3).alias("cw"),
           pl.col("r").mean().round(3).alias("pnl/b%"), pl.col("rr").mean().round(3).alias("res/b%"),
           (pl.col("r").mean() / pl.col("r").std() * math.sqrt(52)).round(2).alias("sh"),
           (pl.col("r").mean() / pl.col("r").std() * pl.len().sqrt()).round(2).alias("t"),
           pl.col("r").min().round(2).alias("worst/b%"), (pl.col("pnl") > 0).mean().round(2).alias("win")]
    print("== 平日开仓位（%/笔 = 独占预算时的权益收益）；IS 不含 2022，2022 单列")
    print(f.group_by("s", "grp").agg(agg).sort("s", "grp"))


if __name__ == "__main__":
    main()
