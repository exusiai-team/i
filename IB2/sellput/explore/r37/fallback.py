"""#41 R37：IWM 周二到期挂牌前（2021-10 → 2024-04），周五的尾部预算给谁——iwm_fri1（IWM 自己的周五→周一）对 spy_fri2。

背景：只做 IWM 的档（Tier.fill = False）在 2024-04 以前没有 iwm_fri2，周五的预算全给了 spy_fri2；VS15 选流时这个开仓位
被 RUTW 补位占着，但整数张下 RUTW 全段只成交 1 笔（记录 78）。IWM 周一到期 2021-10 起就有。
测法同 budget_unit.py（每组损益 ÷ 每组实际卡住的尾部预算），结构取 iwm_fri2 的 Δ0.25 / 宽 2%（照搬，不在结果上挑）。

在 IB2/ 下运行：python -B sellput/explore/r37/fallback.py"""
import math
import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from budget_unit import OUT, one  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.plugin import registry  # noqa: E402

FLOWS = (("iwm_fri1_d25_w2", "IWM", 4, 1, 0.25, 0.02, date(2021, 10, 15)),
         ("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02, date(2020, 12, 1)))
TUE = date(2024, 4, 19)


def main():
    OUT.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(260)
    st = registry.get("VS15")
    market = load_market([st])
    cal = market.days()
    frames = []
    for name, sym, wd, h, delta, width, start in FLOWS:
        rows = [r for i, d in enumerate(cal) if d.weekday() == wd and d >= start and 0 < i and i + h < len(cal)
                and (r := one(market, st, cal, i, sym, wd, h, delta, width)) is not None]
        frames.append(pl.DataFrame(rows).with_columns(pl.lit(name).alias("s")))
        frames[-1].write_csv(OUT / f"fb_{name}.csv")
    f = pl.concat(frames).with_columns(
        era=pl.when(pl.col("opened") >= TUE).then(pl.lit("2024-04+")).otherwise(pl.lit("<2024-04")),
        yr=pl.col("opened").dt.year(), r=pl.col("pnl") / pl.col("budget") * 100, rres=pl.col("residual") / pl.col("budget") * 100)
    agg = [pl.len().alias("n"), pl.col("otm").mean().round(4).alias("otm"), (pl.col("credit") / pl.col("width")).mean().round(3).alias("cw"),
           pl.col("r").mean().round(3).alias("pnl/b%"), (pl.col("pnl_lim") / pl.col("budget") * 100).mean().round(3).alias("lim/b%"),
           pl.col("rres").mean().round(3).alias("res/b%"), (pl.col("direction") / pl.col("budget") * 100).mean().round(3).alias("dir/b%"),
           (pl.col("r").mean() / pl.col("r").std() * math.sqrt(52)).round(2).alias("sh"), pl.col("r").min().round(2).alias("worst/b%"),
           (pl.col("pnl") > 0).mean().round(2).alias("win")]
    print("== 按段 × 挂牌前后（%/笔 = 独占预算时的权益收益）")
    print(f.group_by("s", "era", "sample").agg(agg).sort("era", "sample", "s"))
    print("== 按年")
    print(f.group_by("s", "yr").agg(agg).sort("yr", "s"))
    pre = f.filter(pl.col("opened") < TUE, pl.col("opened") >= date(2021, 10, 15))
    piv = pre.pivot(on="s", index="opened", values="r").drop_nulls()
    d = (piv["iwm_fri1_d25_w2"] - piv["spy_fri2_d15_w2"]).to_numpy()
    print(f"== 挂牌前同一周 iwm_fri1 − spy_fri2：平均 {d.mean():+.3f}  t {d.mean() / d.std(ddof=1) * math.sqrt(len(d)):+.2f}  n {len(d)}")
    print("== 挂牌前 iwm_fri1 最差 12 笔")
    print(pre.filter(pl.col("s") == "iwm_fri1_d25_w2").sort("r").head(12)
          .select("opened", "expiration", "otm", "move", "credit", "width", "pnl", "r", "rres", "bind"))


if __name__ == "__main__":
    main()
