"""s03 矩阵里有希望的格子按期间、结构拆开：先在每个开仓日内对结构取平均，再跨开仓日算均值与 t 值
（同一天的各结构高度相关，有效样本是开仓日数）。退出：持有到期 / 止盈 50% / 止盈 70% / 周五开的周一平。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
from s02_exits import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

WD = "一二三四五"


def by_day(x, by):
    """先按 (t, by) 平均，再按 by 汇总：天数、均值、t 值、胜率（按天）、最差一天。"""
    d = x.group_by(["t", *by]).agg(pl.col("ror").mean())
    return d.group_by(by).agg(pl.len().alias("days"), pl.col("ror").mean().alias("mean"),
                             (pl.col("ror").mean() / pl.col("ror").std() * pl.len().sqrt()).alias("t"),
                             (pl.col("ror") > 0).mean().alias("win"), pl.col("ror").min().alias("worst")).sort(by)


def exits_table(s, p):
    """每笔在几种退出规则下的 ror：到期、止盈 50/70、第 1 个收盘平。"""
    out = []
    for name, cond in (("到期", pl.lit(False)), ("tp50", tp_rule(0.5)), ("tp70", tp_rule(0.7)), ("k1", pl.col("j") == 1)):
        e = first_exit(p, cond).with_columns(pl.lit(name).alias("exit"))
        out.append(e)
    return pl.concat(out).join(s.select("sid", "t", "wd", "wk", "dte", "vrp", "per", "sd", "ld"), on="sid")


if __name__ == "__main__":
    tg = pl.read_parquet(HERE / "s01_target.parquet")
    s = trades(0.5).join(tg.filter(pl.col("sd").is_in([0.20, 0.25, 0.30, 0.35, 0.40]) & pl.col("ld").is_in([0.02, 0.05, 0.10, 0.15]))
                         .unique("sid"), on="sid").filter(pl.col("wk").is_between(1, 4))
    p = points(s)
    ex = exits_table(s, p)
    ex.write_parquet(HERE / "s04_exits.parquet")
    for gate, cond in (("全部", pl.lit(True)), ("VRP ≥ 0.05", pl.col("vrp") >= 0.05), ("VRP ≥ 0.10", pl.col("vrp") >= 0.10),
                       ("VRP ≥ 0.15", pl.col("vrp") >= 0.15)):
        x = ex.filter(cond)
        print(f"\n=== {gate}：开仓星期 × wk × 退出，按期间（按天平均的 mean ror，括号外为全段 t 值）")
        a = by_day(x, ["wd", "wk", "exit"]).select("wd", "wk", "exit", "days", "mean", "t", "win")
        b = by_day(x, ["wd", "wk", "exit", "per"]).pivot(on="per", index=["wd", "wk", "exit"], values="mean")
        print(a.join(b, on=["wd", "wk", "exit"]).filter(pl.col("exit") != "k1").sort("wd", "wk", "exit")
              .with_columns(pl.col("wd").map_elements(lambda v: WD[v], return_dtype=pl.String)))
    x = ex.filter(pl.col("vrp") >= 0.10)
    print("\n=== VRP ≥ 0.10、周五开：结构 × wk × 退出（全段 mean ror / 较差期间 mean）")
    c = by_day(x.filter(pl.col("wd") == 4), ["sd", "ld", "wk", "exit"]).select("sd", "ld", "wk", "exit", "days", "mean", "t")
    cp = by_day(x.filter(pl.col("wd") == 4), ["sd", "ld", "wk", "exit", "per"]).group_by("sd", "ld", "wk", "exit").agg(pl.col("mean").min().alias("min_per"))
    print(c.join(cp, on=["sd", "ld", "wk", "exit"]).filter(pl.col("exit").is_in(["到期", "tp70"])).sort("wk", "exit", "sd", "ld"))
    print("\n=== VRP ≥ 0.10、任意开仓日：结构 × wk（持有到期 / 止盈 70%）")
    c = by_day(x, ["sd", "ld", "wk", "exit"]).select("sd", "ld", "wk", "exit", "days", "mean", "t")
    cp = by_day(x, ["sd", "ld", "wk", "exit", "per"]).group_by("sd", "ld", "wk", "exit").agg(pl.col("mean").min().alias("min_per"))
    print(c.join(cp, on=["sd", "ld", "wk", "exit"]).filter(pl.col("exit").is_in(["到期", "tp70"])).sort("wk", "exit", "sd", "ld"))
