"""#121 第4轮 H6 深挖②：GXP 的"正 gamma"是不是朴素状态的换皮？
(a) 引擎里实际开了的周五单（FB / g60 基档，限价），大亏（< −2% 权益）落在负 gamma 的比例 vs 负 gamma 的基础比例，二项检验；
(b) 不用期权数据的代理，各挑与正 gamma 同比例（26.8%）的周五：按过去 52 个周五的滚动分位（因果，前 20 周不挑）
    MOM  20 日涨幅最高；HI  离 60 日最高收盘最近；LV  RV20 最低；ABV 13:30 价格高于 MA20 的幅度最大（σ 单位）
输出 out/proxy_fri.parquet（d, MOM, HI, LV, ABV, P810）。在 IB2/ 下运行：uv run python -B sellput/explore/gex/proxy.py"""
import math
import sys
from pathlib import Path
import numpy as np
import polars as pl
from scipy.stats import binomtest
sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT  # noqa: E402
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402

F = pl.read_parquet(OUT / "futu_fri.parquet").select("d", "P810", "S810", "sd").drop_nulls().sort("d")
px = daily("IWM").select("date", "close").sort("date"); dts, cl = px["date"].to_list(), px["close"].to_numpy()
sc = {k: [] for k in ("MOM", "HI", "LV", "ABV")}
for d, S, sd in zip(F["d"], F["S810"], F["sd"]):
    i = dts.index(d); c = cl[i - 61:i]
    sc["MOM"].append(math.log(c[-1] / c[-21])); sc["HI"].append(math.log(S / c.max()))
    sc["LV"].append(-np.diff(np.log(c[-21:])).std(ddof=1)); sc["ABV"].append(math.log(S / c[-20:].mean()) / sd)
p = float(F["P810"].mean())
for k, v in sc.items():
    v = np.array(v); flag = np.zeros(len(v), bool)
    for j in range(20, len(v)):
        flag[j] = (v[max(0, j - 52):j] < v[j]).mean() >= 1 - p
    F = F.with_columns(pl.Series(k, flag))
F.write_parquet(OUT / "proxy_fri.parquet")
print("挑中比例：", {k: round(float(F[k].mean()), 3) for k in sc}, "正 gamma", round(p, 3))
print("与正 gamma 的相关：", {k: round(float(np.corrcoef(F[k].cast(float), F["P810"].cast(float))[0, 1]), 2) for k in sc})
for base in ("fb", "g60"):
    tr = pl.read_parquet(OUT / f"tr_{base}_BASE0.parquet").filter(pl.col("tag").str.contains("fri")).with_columns(pl.col("opened").dt.date().alias("d"))
    eq = pl.read_parquet(OUT / f"eq_{base}_BASE0.parquet")
    tr = tr.join(F.select("d", "P810"), on="d", how="inner").join_asof(eq.rename({"date": "d"}).sort("d"), on="d", strategy="backward")
    tr = tr.with_columns((pl.col("pnl") / pl.col("equity")).alias("pct"))
    big = tr.filter(pl.col("pct") < -0.02); base_neg = 1 - float(tr["P810"].mean())
    k = int((~big["P810"]).sum())
    print(f"{base}：开了 {tr.height} 个周五，负 gamma 占 {base_neg:.2f}；大亏（< −2% 权益）{big.height} 次，其中负 gamma {k} 次；"
          f"二项检验 p = {binomtest(k, big.height, base_neg, alternative='greater').pvalue:.2f}")
