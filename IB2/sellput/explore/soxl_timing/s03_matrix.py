"""开仓星期 × 到期远近（本周 / 下周 / …）× 第 k 个收盘平（或持有到期）的矩阵，SOXL 真实期权 EOD，含成本。
回答：哪天开、拿几天、用哪个到期日，每单位风险资金-时间赚得最多；VRP 门槛下是否改变。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s02_exits import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

WD = "一二三四五"

if __name__ == "__main__":
    s = trades(0.5)
    tg = pl.read_parquet(HERE / "s01_target.parquet")
    core = tg.filter(pl.col("sd").is_in([0.25, 0.30, 0.35]) & pl.col("ld").is_in([0.05, 0.08, 0.10])).unique("sid")
    s = s.join(core.select("sid"), on="sid")
    p = points(s).join(s.select("sid", "t", "wd", "wk", "dte", "hold_td", "vrp", "per"), on="sid")
    # 第 k 个收盘平：k ≥ 到期 → 到期结算
    p = p.with_columns(pl.when(pl.col("expiry")).then(pl.lit("到期")).otherwise(pl.col("j").cast(pl.String)).alias("k"),
                       pl.col("j").alias("hold"))
    for gate, cond in (("全部", pl.lit(True)), ("VRP ≥ 0.10", pl.col("vrp") >= 0.10), ("VRP ≥ 0.15", pl.col("vrp") >= 0.15)):
        x = p.filter(cond)
        print(f"\n=== {gate}：开仓星期 × wk × 平仓第 k 个收盘（mean ror / 每持有日 ror / g20）")
        m = summarize(x, ["wd", "wk", "k"]).filter(pl.col("n") >= 60)
        m = m.with_columns(pl.col("wd").map_elements(lambda v: WD[v], return_dtype=pl.String))
        print(m.filter(pl.col("wk") <= 3))
        print(f"--- {gate}：分期间 mean ror（wk ≤ 1）")
        print(summarize(x.filter(pl.col("wk") <= 1), ["wd", "wk", "k", "per"]).filter(pl.col("n") >= 20)
              .pivot(on="per", index=["wd", "wk", "k"], values="mean").sort("wd", "wk", "k"))
