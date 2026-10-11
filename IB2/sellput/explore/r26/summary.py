"""#41 第26轮诊断汇总（记录 56 里的表都从这里出）。先跑 anatomy.py、cost.py、eve.py。
用法（IB2/ 下）：python -B -W ignore sellput/explore/r26/summary.py [变体，默认 VS15]"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.engine.market import _read_daily  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
STREAMS = ["iwm_fri2_d25_w2", "iwm_mon1_d25_w8", "iwm_mon2_d10_w8", "spy_fri2_d15_w2", "spy_thu6_d40_w16", "spy_fri5_d20_w8"]
pl.Config.set_tbl_rows(120)
pl.Config.set_tbl_width_chars(250)
pl.Config.set_tbl_cols(30)


def main(name="VS15"):
    a = (pl.read_parquet(OUT / f"anatomy_{name}.parquet").join(pl.read_parquet(OUT / f"cost_{name}.parquet"), on="id")
         .with_columns(tag=pl.col("tag").str.replace("~rutw", ""), d0=pl.col("opened").dt.date()))
    a = a.with_columns(per=pl.when(pl.col("d0") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")))
    print("## 1. 各流盈亏与出场")
    print(a.group_by("tag").agg(pl.len().alias("n"), (pl.col("pnl") < 0).sum().alias("亏损笔数"),
                                pl.col("pnl").filter(pl.col("pnl") < 0).sum().round(0).alias("亏损合计"),
                                pl.col("pnl").filter(pl.col("pnl") > 0).sum().round(0).alias("盈利合计"),
                                pl.col("pnl").sum().round(0).alias("净")).sort("净", descending=True))
    print(a.group_by("tag", "exit").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0)).sort("tag", "exit"))

    print("## 2. iwm_fri2 亏损单的路径（标的相对短腿）")
    iwm = _read_daily("IWM").select("date", "open", "close")
    d, o, c = iwm["date"].to_list(), iwm["open"].to_list(), iwm["close"].to_list()
    ix = {v: i for i, v in enumerate(d)}
    rows = []
    for r in a.filter((pl.col("tag") == "iwm_fri2_d25_w2") & (pl.col("pnl") < 0)).sort("d0").iter_rows(named=True):
        i, Ks = ix[r["d0"]], r["F"] * (1 - r["dist"])
        rows.append({"开仓": r["d0"], "pnl": round(r["pnl"]), "出场": r["exit"], "开仓距离": round(r["dist"], 4),
                     "周一开": round(o[i + 1] / Ks - 1, 4), "周一收": round(c[i + 1] / Ks - 1, 4),
                     "周二开": round(o[i + 2] / Ks - 1, 4), "周二收": round(c[i + 2] / Ks - 1, 4),
                     "cw": round(r["cw"], 3), "give": round(r["give"], 3)})
    print(pl.DataFrame(rows))

    e = pl.read_parquet(OUT / f"eve_{name}.parquet").with_columns(d=pl.col("pnl_eve") - pl.col("pnl"))
    print("## 3. 到期前夜收盘按对手价整组平掉：按前夜 σ 距离 z 分组（实际 vs 前夜平）")
    for tag in ("iwm_fri2_d25_w2", "spy_fri2_d15_w2", "iwm_mon2_d10_w8", "spy_thu6_d40_w16"):
        x = e.filter(pl.col("tag") == tag).with_columns(zb=pl.col("z").cut([0, 0.5, 1, 1.5, 2, 3]))
        print(tag, x.group_by("zb").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("实际"),
                                         pl.col("pnl_eve").sum().round(0).alias("前夜平"),
                                         (pl.col("pnl") < 0).sum().alias("亏损笔数")).sort("zb").rows())

    print("## 4. 按开仓时权利金厚度 cw = 对手价权利金 / 宽度 在各流内分三档（全段排名），IS / OOS 分开")
    b = a.filter(pl.col("tag").is_in(STREAMS[:5])).with_columns(q=pl.col("cw").rank().over("tag") / pl.len().over("tag"))
    b = b.with_columns(档=pl.when(pl.col("q") <= 1 / 3).then(pl.lit("薄")).when(pl.col("q") <= 2 / 3).then(pl.lit("中"))
                       .otherwise(pl.lit("厚")))
    agg = [pl.len().alias("n"), pl.col("cw").median().round(3).alias("cw中位"), pl.col("give").median().round(3).alias("give中位"),
           pl.col("ret_risk").mean().round(4).alias("每单位风险收益"), (pl.col("pnl") < 0).mean().round(2).alias("亏损率"),
           pl.col("pnl").sum().round(0).alias("盈亏")]
    print(b.group_by("per", "档").agg(*agg).sort("per", "档"))
    print(b.group_by("tag", "档").agg(*agg).sort("tag", "档"))
    print(b.group_by("tag", "per").agg(pl.corr("give", "cw", method="spearman").round(2).alias("give~cw"),
                                       pl.corr("cw", "iv", method="spearman").round(2).alias("cw~iv")).sort("tag", "per"))


if __name__ == "__main__":
    main(*sys.argv[1:])
