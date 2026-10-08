"""平仓日标准：同一批开仓（VRP ≥ 0.10 的收盘开，第 1–4 周到期，短腿 0.30Δ / 长腿 0.10Δ 及邻近），比较各种退出规则的
每笔 ror、持有天数、每持有日 ror（资金-时间效率）与三段。规则都在收盘判断：
  到期 / 止盈 p / 止盈 70% + 剩 ≤ k 个交易日就平 / 止盈 70% + 当天 VRP < v 就平 / 止盈 70% + 剩余中间价 ≤ r × 宽度就平 /
  止盈 70% + 短腿 Δ ≥ d 就平 / 周五开的周一平。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s02_exits import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
from s04_cells import by_day

if __name__ == "__main__":
    tg = pl.read_parquet(HERE / "s01_target.parquet")
    s = trades(0.5).join(tg.filter(pl.col("sd").is_in([0.25, 0.30, 0.35]) & pl.col("ld").is_in([0.05, 0.10])).unique("sid"), on="sid")
    last = s.group_by("t", "wk").agg(pl.col("E").max().alias("E"))
    s = s.join(last, on=["t", "wk", "E"]).filter(pl.col("wk").is_between(1, 4) & (pl.col("vrp") >= 0.10))
    vr = feats_all().select("date", pl.col("vrp").alias("vrp_now"))
    p = points(s).join(s.select("sid", "hold_td"), on="sid").join(vr, on="date", how="left").with_columns(
        (pl.col("hold_td") - pl.col("j")).alias("td_left"))
    tp7 = tp_rule(0.7)
    rules = {"到期": pl.lit(False), "tp30": tp_rule(0.3), "tp50": tp_rule(0.5), "tp70": tp7, "tp90": tp_rule(0.9)}
    for k in (1, 2, 3, 5):
        rules[f"tp70+剩{k}天"] = tp7 | (pl.col("td_left") <= k)
    for v in (0.0, -0.10):
        rules[f"tp70+vrp<{v}"] = tp7 | (pl.col("vrp_now") < v)
    for r in (0.03, 0.05, 0.10):
        rules[f"tp70+剩值≤{r}W"] = tp7 | (pl.col("M") <= r * pl.col("W"))
    for dd in (0.5, 0.7):
        rules[f"tp70+Δ≥{dd}"] = tp7 | (pl.col("dS") >= dd)
    for m in (1.0, 2.0):
        rules[f"tp70+亏{m}×权利金"] = tp7 | (pl.col("X") - pl.col("C") >= m * pl.col("C"))
    out = []
    for name, cond in rules.items():
        e = first_exit(p, cond & ~pl.col("expiry")).join(s.select("sid", "t", "wd", "wk", "per"), on="sid").with_columns(pl.lit(name).alias("rule"))
        out.append(e)
    ex = pl.concat(out)
    ex.write_parquet(HERE / "s08.parquet")
    pl.Config.set_tbl_rows(300)
    for wk in (1, 2, 3, 4):
        x = ex.filter(pl.col("wk") == wk)
        a = by_day(x, ["rule"]).select("rule", "days", "mean", "t", "win", "worst")
        h = x.group_by("rule").agg(pl.col("hold").mean().alias("hold"), (pl.col("ror").sum() / pl.col("hold").sum()).alias("per_day"),
                                   pl.col("ror").quantile(0.05).alias("q05"))
        b = by_day(x, ["rule", "per"]).pivot(on="per", index="rule", values="mean")
        print(f"\n=== 第 {wk} 周到期（VRP ≥ 0.10 任意日开）")
        print(a.join(h, on="rule").join(b, on="rule").sort("mean", descending=True))
    x = ex.filter((pl.col("wk") == 1) & (pl.col("wd") == 4))
    print("\n=== 周五开下周五到期")
    a = by_day(x, ["rule"]).select("rule", "days", "mean", "t", "win", "worst")
    h = x.group_by("rule").agg(pl.col("hold").mean().alias("hold"), (pl.col("ror").sum() / pl.col("hold").sum()).alias("per_day"))
    b = by_day(x, ["rule", "per"]).pivot(on="per", index="rule", values="mean")
    print(a.join(h, on="rule").join(b, on="rule").sort("mean", descending=True))
