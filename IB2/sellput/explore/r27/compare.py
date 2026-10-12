"""#41 第27轮：预留变体对母档的拆解（记录 61 的表从这里出）。全段 $25k：最大回撤区间、各流盈亏（IS / OOS）、
回撤区间里两边各流的盈亏差、iwm_fri2 最大的几笔亏损。
用法（IB2/ 下）：python -B -W ignore sellput/explore/r27/compare.py VS15RF VS15 [VS15RF50 VS15 ...]（成对给：新 对照）"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin import registry  # noqa: E402

pl.Config.set_tbl_rows(60)
pl.Config.set_tbl_width_chars(220)


def dd_episode(eq: pl.DataFrame):
    e = eq.with_columns(peak=pl.col("equity").cum_max()).with_columns(dd=pl.col("equity") / pl.col("peak") - 1)
    i = e["dd"].arg_min()
    pk = e.filter((pl.col("date") <= e["date"][i]) & (pl.col("equity") == e["peak"][i]))["date"][-1]
    return pk, e["date"][i], e["dd"][i]


def per_stream(tr: pl.DataFrame, a=None, b=None):
    t = tr.with_columns(tag=pl.col("tag").str.replace("~rutw", ""), d0=pl.col("opened").dt.date())
    if a is not None:
        t = t.filter((pl.col("d0") >= a) & (pl.col("d0") <= b))
    return t.with_columns(per=pl.when(pl.col("d0") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")))


def main(names):
    pairs = list(zip(names[::2], names[1::2]))
    sts = {n: registry.get(n) for n in dict.fromkeys(names)}
    m = load_market(list(sts.values()))
    res = {n: backtest(st, m, spec.CAPITAL, "FULL") for n, st in sts.items()}
    for new, base in pairs:
        print(f"\n# {new} 对 {base}")
        for n in (new, base):
            pk, tr, dd = dd_episode(res[n].equity)
            print(f"{n}: 最大回撤 {dd:.2%}，{pk} → {tr}")
        pk, tr, _ = dd_episode(res[new].equity)
        agg = [pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl")]
        x = per_stream(res[new].trades).group_by("tag", "per").agg(*agg)
        y = per_stream(res[base].trades).group_by("tag", "per").agg(*agg)
        print(x.join(y, on=["tag", "per"], how="full", suffix="_base", coalesce=True).sort("per", "tag"))
        print(f"{new} 的回撤区间 {pk} → {tr} 里开的单：")
        x = per_stream(res[new].trades, pk, tr).group_by("tag").agg(*agg)
        y = per_stream(res[base].trades, pk, tr).group_by("tag").agg(*agg)
        print(x.join(y, on="tag", how="full", suffix="_base", coalesce=True).sort("tag"))
        for n in (new, base):
            print(n, "iwm_fri2 最大 5 笔亏损：")
            print(per_stream(res[n].trades).filter(pl.col("tag") == "iwm_fri2_d25_w2").sort("pnl").head(5)
                  .select("d0", "qty", pl.col("pnl").round(0)))


if __name__ == "__main__":
    main(sys.argv[1:])
