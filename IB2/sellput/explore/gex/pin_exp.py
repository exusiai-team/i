"""#121 第4轮 H8b：到期日钉价，无假设对照。每个 IWM 到期日 E（2020 起全部到期，另单看周二 / 周一到期）：
  前一交易日 06:30 的 OI（反映 E−2 收盘）与 E 当天 06:30 的 OI（反映 E−1 收盘）各算一次；钉价点 Kp = 该到期 call + put OI 最大的行权价（前收 ±3% 内）；
  对照 Kc = 在前收另一侧、与 Kp 同距离的行权价（取最近的整数行权价）。
  比较到期日收盘离 Kp 与离 Kc 的距离（σ 单位），配对差 < 0 = 被吸向钉价点。另报 Kp 在前收下方时（像我们的短腿位置）的到期破位率对比。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/pin_exp.py"""
import math
import sys
from pathlib import Path
import numpy as np
import polars as pl
sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT  # noqa: E402
from futu import tstat  # noqa: E402
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
ch = pl.read_parquet(OUT / "chain_IWM.parquet").select("d", "exp", "K", "oi")
px = daily("IWM").select("date", "close").sort("date"); dts, cl = px["date"].to_list(), px["close"].to_numpy()
pos = {d: i for i, d in enumerate(dts)}
exps = sorted(set(ch["exp"].unique().to_list()) & set(dts))
by = {k: g for k, g in ch.group_by(["d", "exp"])}
rows = []
for E in exps:
    i = pos[E]
    if i < 22:
        continue
    sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
    for lag, od in ((1, dts[i]), (2, dts[i - 1])):           # od 当天 06:30 的 OI 反映 od 前一交易日收盘
        g = by.get((od, E))
        S0 = float(cl[pos[od] - 1])
        if g is None:
            continue
        k = g.group_by("K").agg(pl.col("oi").sum()).filter(((pl.col("K") / S0).log().abs() <= 0.03) & ((pl.col("K") % 1) == 0)).sort("oi", descending=True)
        if k.height < 5:
            continue
        Kp = float(k["K"][0])
        if abs(Kp - S0) < 0.5:
            continue
        Kc = float(round(2 * S0 - Kp))
        SE = float(cl[i])
        rows.append(dict(E=E, wd=E.weekday(), lag=lag, below=Kp < S0, dp=abs(math.log(SE / Kp)) / sd, dc=abs(math.log(SE / Kc)) / sd,
                         d0=abs(math.log(S0 / Kp)) / sd, brk_p=(SE < Kp) if Kp < S0 else None, brk_c=(SE < Kc) if Kc < S0 else None))
X = pl.DataFrame(rows).with_columns((pl.col("dp") - pl.col("dc")).alias("diff"))
for nm, s in (("全部到期", X), ("周二到期", X.filter(pl.col("wd") == 1)), ("周一到期", X.filter(pl.col("wd") == 0)), ("周五到期", X.filter(pl.col("wd") == 4))):
    for lag in (1, 2):
        q = s.filter(pl.col("lag") == lag)
        if q.height < 20:
            continue
        mu, t = tstat(q["diff"].to_numpy())
        print(f"  {nm} 提前 {lag} 天定钉价点：n {q.height}  离钉价点 {q['dp'].mean():.3f}σ 对 对称点 {q['dc'].mean():.3f}σ，差 {mu:+.3f}（t {t:+.2f}）；起点距离 {q['d0'].mean():.2f}σ")
q = X.filter(pl.col("lag") == 1)
b, c = q.filter(pl.col("below"))["brk_p"].drop_nulls(), q.filter(~pl.col("below"))["brk_c"].drop_nulls()
print(f"  前收下方的钉价点到期被跌破的比例 {b.mean():.3f}（n {b.len()}）；同距离的对称点（钉价点在上方时的下方对称点）{c.mean():.3f}（n {c.len()}）")
