"""s01 面板上的退出规则：每笔 spread 在任意收盘提前平、或持有到期结算，得到 ror = 盈亏 / 最大亏损。

成交：开仓 C = 中间价 − slip × 半价差；提前平 X = 中间价 + slip × 半价差（夹在 [0, W]）；
佣金 $0.65/张/腿/次，到期价外的腿不收平仓佣金。ML = W − C + 4 × 佣金。
points(slip) 给每笔每个可平仓的点（第 j 个收盘，最后一个点 = 到期结算），各种规则都是"第一个满足条件的点"。
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

FEE = 0.65 / 100


def trades(slip=0.5, max_cw=0.9):
    sp = pl.read_parquet(HERE / "s01_spread.parquet")
    s = sp.with_columns((pl.col("M0") - slip * pl.col("H0")).alias("C")).filter(
        (pl.col("C") > 0) & (pl.col("C") < max_cw * pl.col("W"))).with_columns((pl.col("W") - pl.col("C") + 4 * FEE).alias("ML"))
    return s.join(feats_all(), left_on="t", right_on="date", how="left").with_columns(period_expr())


def points(s, slip=0.5):
    """每笔的所有平仓点：路径上的收盘（提前平）+ 到期结算。列：sid, j, date, X, fees, expiry, M, dS, S, ror。"""
    pa = pl.read_parquet(HERE / "s01_path.parquet").join(s.select("sid", "W", "C", "ML"), on="sid")
    early = pa.select("sid", "j", "date", "S", "M", "H", "dS", "ivS", "W", "C", "ML").with_columns(
        pl.min_horizontal(pl.max_horizontal(pl.col("M") + slip * pl.col("H"), pl.lit(0.0)), pl.col("W")).alias("X"),
        pl.lit(4 * FEE).alias("fees"), pl.lit(False).alias("expiry"))
    fin = s.select("sid", pl.col("hold_td").cast(pl.Int64).alias("j"), pl.col("exp_date").alias("date"), pl.col("S_E").alias("S"),
                   pl.col("settle").alias("M"), pl.lit(0.0).alias("H"), pl.lit(None, pl.Float64).alias("dS"), pl.lit(None, pl.Float64).alias("ivS"),
                   "W", "C", "ML", pl.col("settle").alias("X"),
                   (2 * FEE + FEE * ((pl.col("S_E") < pl.col("Ks")).cast(pl.Float64) + (pl.col("S_E") < pl.col("Kl")).cast(pl.Float64))).alias("fees"),
                   pl.lit(True).alias("expiry"))
    p = pl.concat([early, fin], how="vertical_relaxed").sort("sid", "j")
    return p.with_columns(((pl.col("C") - pl.col("X") - pl.col("fees")) / pl.col("ML")).alias("ror"))


def first_exit(p, cond):
    """cond = 在某个点触发平仓的表达式；没有触发就到期结算。返回每笔一行：退出点的 j / date / ror / expiry。"""
    hit = p.filter(cond | pl.col("expiry")).group_by("sid", maintain_order=True).first()
    return hit.select("sid", pl.col("j").alias("hold"), pl.col("date").alias("exit_date"), "ror", "expiry", "X")


def tp_rule(tp):
    return pl.lit(False) if tp is None else (pl.col("X") <= (1 - tp) * pl.col("C")) & ~pl.col("expiry")


def feats_all():
    """开仓日特征：spread.features（vrp = 7 天 ATM IV − rv20 等）+ 14 / 21 天 ATM IV、Parkinson 波动、VIX。"""
    daily, q, feats, ch = load_local("SOXL")
    f = feats_plus(daily, q, feats)
    f21 = SP.features(daily, q, atm_dte=21).select("date", pl.col("iv_atm").alias("iv21"))
    d = daily.sort("date").with_columns(
        ((pl.col("high") / pl.col("low")).log() ** 2 / (4 * np.log(2))).rolling_mean(10).sqrt().mul(np.sqrt(252)).alias("pk10"),
        ((pl.col("high") / pl.col("low")).log() ** 2 / (4 * np.log(2))).rolling_mean(20).sqrt().mul(np.sqrt(252)).alias("pk20"),
        (pl.col("close") / pl.col("close").rolling_max(20) - 1).alias("dd20"),
        (pl.col("close").log().diff().rolling_std(5) * np.sqrt(252)).alias("rv5"))
    from _yf import yfraw
    vix = yfraw("^VIX").select("date", pl.col("close").alias("vix"))
    return (f.join(f21, on="date", how="left").join(d.select("date", "pk10", "pk20", "dd20", "rv5"), on="date", how="left")
            .join(vix, on="date", how="left").with_columns(pl.col("vix").forward_fill()))


def period_expr(col="t"):
    return (pl.when(pl.col(col) < SP.DEV[0]).then(pl.lit("P0")).when(pl.col(col) <= SP.DEV[1])
            .then(pl.lit("DEV")).otherwise(pl.lit("REP")).alias("per"))


def summarize(df, by, f=0.2):
    """均值 ror、胜率、2% 分位、最差、每持有交易日 ror（风险资金-时间收益）、g_f = E[ln(1 + f·ror)]。"""
    return df.group_by(by).agg(
        pl.len().alias("n"), pl.col("t").n_unique().alias("days"), pl.col("ror").mean().alias("mean"),
        (pl.col("ror") > 0).mean().alias("win"), pl.col("ror").quantile(0.02).alias("q02"), pl.col("ror").min().alias("worst"),
        pl.col("hold").mean().alias("hold"), (pl.col("ror").sum() / pl.col("hold").clip(1).sum()).alias("per_day"),
        (1 + f * pl.col("ror")).log().mean().alias(f"g{int(f * 100)}")).sort(by)
