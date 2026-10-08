"""周五快轮（周五收盘开下周五到期、止盈 50%）的补充检查，只用真实数据：
  1) 结构表：短腿 Δ × 长腿 Δ 的 mean ror / 三段 / 每持有日 ror（VRP ≥ 0.10）；
  2) 平仓日分布：止盈落在下周一 / 二 / 三 / 四，还是拖到到期；
  3) 尾部：定稿组合里长腿离现价多远 + SOXL 真实"周五 → 下周五 / 3 周后周五"跌幅次数（两者不合成净值）；
  4) 2026-08-17 起新增的周一 / 周三到期：周五开的样本。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s10_frontier import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
from s02_exits import trades, points, first_exit, tp_rule
from s04_cells import by_day
from _yf import yfraw

if __name__ == "__main__":
    pl.Config.set_tbl_rows(100)
    tg = pl.read_parquet(HERE / "s01_target.parquet")
    s = trades(0.5).join(tg, on="sid")
    last = s.group_by("t", "wk").agg(pl.col("E").max().alias("E"))
    fri = s.join(last, on=["t", "wk", "E"]).filter((pl.col("wd") == 4) & (pl.col("wk") == 1) & (pl.col("vrp") >= 0.10))
    e = first_exit(points(fri.unique("sid")), tp_rule(0.5)).join(fri.select("sid", "t", "sd", "ld", "per"), on="sid")
    a = by_day(e, ["sd", "ld"]).select("sd", "ld", "days", "mean", "t", "worst")
    b = by_day(e, ["sd", "ld", "per"]).pivot(on="per", index=["sd", "ld"], values="mean")
    h = e.group_by("sd", "ld").agg((pl.col("ror").sum() / pl.col("hold").sum()).alias("per_day"))
    print("=== 1) 周五快轮结构（VRP ≥ 0.10，止盈 50%）")
    print(a.join(b, on=["sd", "ld"]).join(h, on=["sd", "ld"]).sort("sd", "ld"))

    core = e.filter(pl.col("sd").is_in([0.25, 0.30, 0.35]) & pl.col("ld").is_in([0.05, 0.10]))
    print("\n=== 2) 平仓日分布（短腿 0.25–0.35Δ × 长腿 0.05–0.10Δ）")
    print(core.with_columns(pl.when(pl.col("expiry")).then(pl.lit("到期")).otherwise(pl.col("hold").cast(pl.String)).alias("平仓"))
          .group_by("平仓").agg(pl.len().alias("n"), pl.col("ror").mean().alias("mean"), pl.col("ror").min().alias("worst")).sort("平仓"))

    print("\n=== 3) 尾部：长腿价外距离（C0.10 r8 + W1 r20，全段）与 SOXL 真实跌幅次数")
    _, k = run_multi([leg_core(0.10), leg_fri_g(0.10)], 0.7, periods={"FULL": FULL}, keep=True)
    acct = k["acct"].with_columns((1 - pl.col("K_long") / pl.col("S")).alias("otm_l"), (1 - pl.col("K_short") / pl.col("S")).alias("otm_s"))
    print(acct.group_by("leg").agg(pl.len(), pl.col("otm_s").median(), pl.col("otm_l").median().alias("otm_l_med"),
                                   pl.col("otm_l").quantile(0.1).alias("otm_l_p10"), pl.col("otm_l").quantile(0.9).alias("otm_l_p90"),
                                   (pl.col("ror") < -0.5).sum().alias("亏过半"), pl.col("ror").min().alias("worst")))
    px = yfraw("SOXL").sort("date").filter(pl.col("date").dt.weekday() == 5).select("date", "adj")
    for hz, lab in ((1, "周五 → 下周五"), (3, "周五 → 3 周后周五")):
        r = px.with_columns((pl.col("adj").shift(-hz) / pl.col("adj") - 1).alias("r")).drop_nulls("r")
        for per, (a_, b_) in {"2010-03 → 2026-09": (date(2010, 1, 1), date(2026, 9, 24)), "样本 2023-07 → 2026-09": (date(2023, 7, 1), date(2026, 9, 24))}.items():
            x = r.filter(pl.col("date").is_between(a_, b_))
            yrs = x.height / 52
            print(lab, per, "周数", x.height, {f"≤-{th:.0%}": (int((x["r"] <= -th).sum()), round(float((x["r"] <= -th).sum()) / yrs, 2))
                                            for th in (0.10, 0.15, 0.20, 0.25, 0.30, 0.40)})

    print("\n=== 4) 新增周一 / 周三到期（2026-08-17 起），周五开，0.30Δ / 0.10Δ，止盈 50%")
    n = s.filter((pl.col("t") >= date(2026, 8, 14)) & (pl.col("wd") == 4) & (pl.col("wk") == 1) & (pl.col("sd") == 0.30) & (pl.col("ld") == 0.10))
    n = n.unique("sid").with_columns(pl.col("E").dt.weekday().alias("E_wd"))
    x = first_exit(points(n), tp_rule(0.5)).join(n.select("sid", "t", "E", "E_wd", "vrp"), on="sid")
    print(x.select("t", "E", "E_wd", "hold", "ror", "expiry", "vrp").sort("t", "E"))
