"""U01：长历史真实标的统计——什么状态下 SPX 未来 N 日出现大跌（卖 put 的尾部）。只用真实指数/VIX 日线。"""
import numpy as np, polars as pl
from data import yf_daily
spx = yf_daily("^GSPC").select("date", pl.col("close").alias("spx"), pl.col("low").alias("low"))
vix = yf_daily("^VIX").select("date", pl.col("close").alias("vix"))
v3 = yf_daily("^VIX3M").select("date", pl.col("close").alias("vix3m"))
d = spx.join(vix, on="date").join(v3, on="date", how="left").sort("date")
c = d["spx"].to_numpy(); lo = d["low"].to_numpy()
lr = np.diff(np.log(c), prepend=np.nan)
N = 21
fwd = np.full(len(c), np.nan); fmin = np.full(len(c), np.nan)
for i in range(len(c) - N):
    fwd[i] = c[i + N] / c[i] - 1
    fmin[i] = lo[i + 1:i + N + 1].min() / c[i] - 1
rv20 = pl.Series(lr).rolling_std(20).to_numpy() * np.sqrt(252) * 100
ma200 = pl.Series(c).rolling_mean(200).to_numpy()
ret5 = np.concatenate([[np.nan]*5, c[5:] / c[:-5] - 1])
d = d.with_columns(pl.Series("fwd", fwd), pl.Series("fmin", fmin), pl.Series("rv20", rv20),
                   pl.Series("trend", c > ma200), pl.Series("ret5", ret5)).with_columns(
    (pl.col("vix") / pl.col("vix3m")).alias("ts"), (pl.col("vix") - pl.col("rv20")).alias("vrp")).drop_nulls(["fwd", "rv20"])
def tab(col, bins, labels, df=d):
    t = df.with_columns(pl.col(col).cut(bins, labels=labels).alias("b")).group_by("b").agg(
        pl.len().alias("n"), pl.col("fwd").mean().alias("fwd_mean"), (pl.col("fwd") < -0.05).mean().alias("p_fwd<-5%"),
        (pl.col("fmin") < -0.07).mean().alias("p_path<-7%"), pl.col("fwd").quantile(0.02).alias("q2")).sort("b")
    print(f"--- {col} (21d fwd, {df['date'].min()}..)"); print(t)
with pl.Config(tbl_rows=20, float_precision=3):
    tab("vix", [12, 15, 20, 25, 30, 40], ["<12", "12-15", "15-20", "20-25", "25-30", "30-40", ">40"])
    tab("ts", [0.85, 0.9, 0.95, 1.0, 1.1], ["<.85", ".85-.9", ".9-.95", ".95-1", "1-1.1", ">1.1"], d.drop_nulls("ts"))
    tab("vrp", [-5, 0, 3, 6, 10], ["<-5", "-5-0", "0-3", "3-6", "6-10", ">10"])
    tab("ret5", [-0.05, -0.02, 0, 0.02], ["<-5%", "-5..-2", "-2..0", "0..2", ">2%"])
    print(d.group_by("trend").agg(pl.len(), pl.col("fwd").mean(), (pl.col("fwd") < -0.05).mean().alias("p<-5%"), (pl.col("fmin") < -0.07).mean().alias("path<-7%")))

print("\n=== 以 VIX 隐含尺度衡量：21 日终值跌破 −z·σ√T 的频率（≈ 卖对应 delta put 的被击穿率）===")
d2 = d.filter(pl.col("fwd").is_not_nan()).with_columns((pl.col("fwd") / (pl.col("vix") / 100 * np.sqrt(21 / 252))).alias("z"),
                         (pl.col("fmin") / (pl.col("vix") / 100 * np.sqrt(21 / 252))).alias("zp"))
# N(-1.645)=5%, N(-1.28)=10%, N(-1.0)=16%（风险中性下的近似，忽略漂移）
def ztab(col, bins, labels, df=d2):
    t = df.with_columns(pl.col(col).cut(bins, labels=labels).alias("b")).group_by("b").agg(
        pl.len().alias("n"), (pl.col("z") < -1.645).mean().alias("z<-1.645(5%)"), (pl.col("z") < -1.28).mean().alias("z<-1.28(10%)"),
        (pl.col("z") < -1.0).mean().alias("z<-1(16%)"), (pl.col("z") < -2.33).mean().alias("z<-2.33(1%)"), pl.col("z").mean().alias("z_mean")).sort("b")
    print(f"--- {col}"); print(t)
with pl.Config(tbl_rows=20, float_precision=3):
    ztab("vix", [12, 15, 20, 25, 30, 40], ["<12", "12-15", "15-20", "20-25", "25-30", "30-40", ">40"])
    ztab("ts", [0.85, 0.9, 0.95, 1.0, 1.1], ["<.85", ".85-.9", ".9-.95", ".95-1", "1-1.1", ">1.1"], d2.drop_nulls("ts"))
    ztab("trend", None, None) if False else None
    print(d2.group_by("trend").agg(pl.len(), (pl.col("z") < -1.645).mean().alias("5%"), (pl.col("z") < -1.28).mean().alias("10%"), (pl.col("z") < -2.33).mean().alias("1%")))
    ztab("ret5", [-0.05, -0.02, 0, 0.02], ["<-5%", "-5..-2", "-2..0", "0..2", ">2%"])
    print(d2.with_columns(pl.col("date").dt.year().alias("y")).group_by("y").agg((pl.col("z") < -1.28).mean().alias("10%"), (pl.col("z") < -2.33).mean().alias("1%")).sort("y").transpose(include_header=False))
