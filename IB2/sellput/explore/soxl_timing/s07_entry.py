"""开仓日标准：哪些收盘可知的特征能预测 spread 的 ror（真实期权 EOD，按开仓日平均后分档，三段分别看）。

样本：每天都开（不设门槛），到期取第 2 / 3 周的周五，短腿 0.25–0.35Δ、长腿 0.05–0.10Δ，止盈 70% 否则持有到期。
特征（开仓日收盘）：
  vrp = 7 天 ATM IV − rv20；vr20 = IV / rv20；vrp_rv10 = IV − rv10；vrp_pk = IV − Parkinson(20)；vrp_E = 所选到期日的 ATM IV − rv20；
  term = 7 天 ATM IV − 21 天 ATM IV（> 0 = 近月更贵，倒挂）；skew = 短腿 IV − 所选到期日 ATM IV；
  ret1 / ret5、dd20（离 20 日高点）、ma20 / ma50、rv5 / rv20、VIX、iv_rank、星期几。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s02_exits import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
from s04_cells import by_day

FEATS = ["vrp", "vr20", "vrp_rv10", "vrp_pk", "vrp_E", "term", "skew", "ret1", "ret5", "dd20", "ma20", "ma50", "rv_ratio", "vix", "iv_rank"]


def sample(wks=(2, 3)):
    tg = pl.read_parquet(HERE / "s01_target.parquet")
    s = trades(0.5).join(tg.filter(pl.col("sd").is_in([0.25, 0.30, 0.35]) & pl.col("ld").is_in([0.05, 0.10])).unique("sid"), on="sid")
    s = s.filter(pl.col("wk").is_in(list(wks)))
    # 每个 (t, wk) 只留当周最后一个到期日（周五）
    last = s.group_by("t", "wk").agg(pl.col("E").max().alias("E"))
    s = s.join(last, on=["t", "wk", "E"])
    p = points(s)
    e = first_exit(p, tp_rule(0.7)).join(s, on="sid")
    return e.with_columns(
        (pl.col("iv_atm") - pl.col("rv10")).alias("vrp_rv10"), (pl.col("iv_atm") - pl.col("pk20")).alias("vrp_pk"),
        (pl.col("iv_E") - pl.col("rv20")).alias("vrp_E"), (pl.col("iv_atm") - pl.col("iv21")).alias("term"),
        (pl.col("iv_s") - pl.col("iv_E")).alias("skew"), (pl.col("rv5") / pl.col("rv20")).alias("rv_ratio"))


def buckets(e, feat, n=5):
    """按开仓日的特征值分 n 档（分位数切点取全样本），每档 mean ror（先按天平均）× 期间。"""
    d = e.group_by("t", "per").agg(pl.col("ror").mean(), pl.col(feat).first()).drop_nulls(feat)
    cuts = [float(d[feat].quantile(k / n)) for k in range(1, n)]
    d = d.with_columns(pl.col(feat).cut(cuts, labels=[f"q{k + 1}" for k in range(n)]).alias("b"))
    a = d.group_by("b").agg(pl.len().alias("days"), pl.col(feat).median().alias("med"), pl.col("ror").mean().alias("all"))
    b = d.group_by("b", "per").agg(pl.col("ror").mean()).pivot(on="per", index="b", values="ror")
    return a.join(b, on="b").sort("b").with_columns(pl.lit(feat).alias("feat"))


if __name__ == "__main__":
    e = sample()
    e.write_parquet(HERE / "s07.parquet")
    pl.Config.set_tbl_rows(400)
    print("=== 不设门槛：各特征五分位的 mean ror（三段）")
    print(pl.concat([buckets(e, f) for f in FEATS], how="diagonal").select("feat", "b", "days", "med", "all", "P0", "DEV", "REP"))
    g = e.filter(pl.col("vrp") >= 0.10)
    print("\n=== VRP ≥ 0.10 之内：其余特征三分位（能不能在门槛之上再挑）")
    print(pl.concat([buckets(g, f, 3) for f in FEATS if f != "vrp"], how="diagonal").select("feat", "b", "days", "med", "all", "P0", "DEV", "REP"))
