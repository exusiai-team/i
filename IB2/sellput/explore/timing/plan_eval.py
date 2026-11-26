"""专题二·深入 PLAN 的 P2–P8（扩样本真实期权面板 panel2.py：2021-10 起每个周五 × 每 10 分钟一笔市价单，不设门槛）。
窗口 12:00–15:30；"随机择时"基准 = 当天窗口内各时刻 ret 的平均。所有比较都是同一天配对，t 值 = 跨天（按日聚类）。
  P2 周末 theta / 波动率溢价的日内形状：各时刻 平价 IV、IV²·T（市场给的到期总方差）对 实现总方差 ln(到期收盘 / F)² 的比
  P3 IV / 权利金触发（实时）：IVHI = 13:00 起平价 IV 创当天窗口新高就卖；IVUP = 平价 IV 比 12:00 高 1 个点就卖；
     CRUP = 权利金 / 宽度 比 12:00 高 5% 就卖；都到 15:30 不触发就 15:30 卖
  P4 盘中动量（Gao et al.）：前收 → 10:00 收益 vs 15:30 → 16:00 收益（1 分钟 K 线，2020 起全部交易日与周五）
  P5 OPEX（每月第三个周五）与否：午后各时刻的 ret 形状
  P6 成本：两腿半价差 / 权利金，各时刻
  P7 最优停止（Longstaff–Schwartz 的配对差版本）：每个时刻 n 回归 ret_n − V_{n+1}（V = 之后按同一政策卖的 ret）于当时的特征，
     预测 ≥ 0 就卖；特征 = 时刻、z_open、dd_hi、z_30、平价 IV − 12:00、权利金 / 12:00 − 1、偏斜（Δ0.10 − 平价 IV）、开盘前净 gamma；
     岭回归、按年向前滚动（训练 < Y，测试 Y = 2023 … 2026）
  P8 分批：13:10 / 13:50 / 14:30 三等份 vs 单笔 13:30（均值、标准差、最差）
在 IB2/ 下运行：python -B sellput/explore/timing/plan_eval.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from yfdata import daily  # noqa: E402
from lowpoint import load_bars  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
WIN = [f"{h:02d}{m:02d}" for h in range(12, 16) for m in range(0, 60, 10) if (h, m) <= (15, 30)]
pl.Config.set_tbl_rows(60).set_tbl_cols(30).set_tbl_width_chars(240)


def tstat(x) -> str:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    return f"{x.mean():+.4f}（t {x.mean() / x.std(ddof=1) * math.sqrt(len(x)):+.2f}，n {len(x)}）"


def load() -> pl.DataFrame:
    x = pl.concat([pl.read_parquet(p) for p in OUT.glob("p2_*.parquet")], how="diagonal_relaxed")
    px = daily("IWM").select(pl.col("date").alias("expiration"), pl.col("close").alias("CE"))
    x = x.join(px, on="expiration", how="left")
    # 日内特征（1 分钟 K 线，截至该分钟）
    bars = load_bars(x["d"].min(), x["d"].max())
    cl = daily("IWM").select("date", "close").sort("date")
    dts, c = cl["date"].to_list(), cl["close"].to_numpy()
    feats = []
    for (d,), g in bars.filter(pl.col("d").is_in(x["d"].unique().implode())).group_by(["d"]):
        g = g.sort("m")
        i = dts.index(d)
        sd = float(np.std(np.diff(np.log(c[i - 21:i])), ddof=1))
        m, cc, h = g["m"].to_numpy(), g["close"].to_numpy(), g["high"].to_numpy()
        hi = np.maximum.accumulate(h)
        for t in sorted(x["t"].unique()):
            mm = int(t[:2]) * 60 + int(t[2:])
            j = np.flatnonzero(m == mm)
            if not len(j):
                continue
            j = int(j[0])
            u = sd * math.sqrt((mm - 570) / 390)
            k = np.flatnonzero(m == mm - 30)
            feats.append(dict(d=d, t=t, sd=sd, z_open=math.log(cc[j] / cc[0]) / u, dd_hi=math.log(cc[j] / hi[j]) / u,
                              z_30=math.log(cc[j] / cc[k[0]]) / (sd * math.sqrt(30 / 390)) if len(k) else 0.0))
    x = x.join(pl.DataFrame(feats), on=["d", "t"], how="left")
    gx = pl.read_parquet(OUT / "lowpoint.parquet").select("d", "gex").unique("d")
    return x.join(gx, on="d", how="left").with_columns(pl.col("d").dt.year().alias("yr"))


def wide(x: pl.DataFrame, col: str) -> pl.DataFrame:
    return x.filter(pl.col("t").is_in(WIN)).pivot(on="t", index="d", values=col).sort("d").select(["d"] + WIN)


def p2(x):
    print("\nP2 各时刻：ret 均值（相对窗口平均，配对 t）、平价 IV、市场方差 / 实现方差")
    w = wide(x, "ret").drop_nulls()
    base = w.select(WIN).mean_horizontal()
    rows = []
    for t in WIN:
        y = x.filter(pl.col("t") == t).drop_nulls(["iv_atm", "CE", "F"])
        iv2T = (y["iv_atm"] ** 2 * y["T"]).mean()
        rv = (np.log(y["CE"] / y["F"]) ** 2).mean()
        diff = (w[t] - base).to_numpy()
        rows.append(dict(t=t, ret=round(float(w[t].mean()), 4), rel=round(float(diff.mean()), 4),
                         t_rel=round(float(diff.mean() / diff.std(ddof=1) * math.sqrt(len(diff))), 2),
                         iv_atm=round(float(y["iv_atm"].mean()), 4), vrp=round(float(iv2T / rv), 3)))
    print(f"  {w.height} 个周五全有 12:00–15:30")
    print(pl.DataFrame(rows))


def policy(w_ret, w_sig, rule):
    """逐天按 rule(信号序列) 选时刻下标；返回选中的 ret 序列。"""
    out = []
    R, S = w_ret.select(WIN).to_numpy(), w_sig.select(WIN).to_numpy()
    for r, s in zip(R, S):
        j = rule(s)
        out.append(r[j])
    return np.array(out)


def p3(x):
    print("\nP3 IV / 权利金触发（相对窗口平均的配对差）")
    keep = wide(x, "ret").drop_nulls()["d"]
    xr = x.filter(pl.col("d").is_in(keep.implode()))
    R = wide(xr, "ret")
    base = R.select(WIN).mean_horizontal().to_numpy()
    i13 = WIN.index("1300")
    last = len(WIN) - 1

    def ivhi(s):
        for j in range(i13, last):
            if np.isfinite(s[j]) and s[j] >= np.nanmax(s[: j + 1]):
                return j
        return last

    def up(th, rel=False):
        def f(s):
            for j in range(1, last):
                if np.isfinite(s[j]) and np.isfinite(s[0]) and ((s[j] / s[0] - 1) if rel else (s[j] - s[0])) >= th:
                    return j
            return last
        return f
    for name, col, rule in (("IVHI", "iv_atm", ivhi), ("IVUP", "iv_atm", up(0.01)), ("CRUP", "cr", up(0.05, True))):
        r = policy(R, wide(xr, col), rule)
        print(f"  {name}: 选中 ret − 随机 {tstat(r - base)}")
    r1330 = R["1330"].to_numpy()
    print(f"  固定 13:30 − 随机 {tstat(r1330 - base)}；固定 15:30 − 随机 {tstat(R['1530'].to_numpy() - base)}")


def p4():
    print("\nP4 盘中动量：前收 → 10:00 收益 vs 15:30 → 16:00 收益（1 分钟 K 线）")
    b = load_bars(date(2020, 1, 2), date(2026, 9, 30))
    cl = daily("IWM").select(pl.col("date").alias("d"), pl.col("close").shift(1).alias("pc"))
    g = (b.group_by("d").agg(pl.col("close").filter(pl.col("m") == 600).first().alias("c10"),
                             pl.col("close").filter(pl.col("m") == 930).first().alias("c1530"),
                             pl.col("close").filter(pl.col("m") == 960).first().alias("c16"))
         .join(cl, on="d").drop_nulls().with_columns((pl.col("c10") / pl.col("pc")).log().alias("r1"),
                                                     (pl.col("c16") / pl.col("c1530")).log().alias("r2")))
    for name, df in (("全部交易日", g), ("周五", g.filter(pl.col("d").dt.weekday() == 5))):
        X, Y = df["r1"].to_numpy(), df["r2"].to_numpy()
        Xc = X - X.mean()
        beta = (Xc * (Y - Y.mean())).sum() / (Xc ** 2).sum()
        se = math.sqrt(((Y - Y.mean() - beta * Xc) ** 2).sum() / (len(X) - 2) / (Xc ** 2).sum())
        print(f"  {name}: n {len(X)}  斜率 {beta:+.4f}  t {beta / se:+.2f}  相关 {np.corrcoef(X, Y)[0, 1]:+.3f}")


def p5(x):
    print("\nP5 OPEX 周五（每月第三个周五）vs 其余：ret 均值（各时刻）")
    w = wide(x, "ret").drop_nulls().with_columns(((pl.col("d").dt.day() >= 15) & (pl.col("d").dt.day() <= 21)).alias("opex"))
    print(w.group_by("opex").agg(pl.len(), *[pl.col(t).mean().round(4) for t in ("1200", "1300", "1330", "1400", "1500", "1530")]))


def p6(x):
    print("\nP6 成本：两腿半价差 / 权利金（各时刻均值）")
    y = x.filter(pl.col("t").is_in(WIN)).with_columns(((pl.col("hs_s") + pl.col("hs_l")) / -pl.col("open_net")).alias("cost"))
    print(y.group_by("t").agg(pl.col("cost").mean().round(4), pl.col("cr").mean().round(4)).sort("t").transpose(include_header=True))


def p7(x):
    print("\nP7 最优停止（配对差 LSM、岭回归、按年向前滚动）")
    keep = wide(x, "ret").drop_nulls()["d"]
    y = x.filter(pl.col("d").is_in(keep.implode()) & pl.col("t").is_in(WIN)).sort("d", "t")
    y = y.with_columns((pl.col("iv_atm") - pl.col("iv_atm").first().over("d")).alias("div"),
                       (pl.col("cr") / pl.col("cr").first().over("d") - 1).alias("dcr"),
                       (pl.col("iv_10") - pl.col("iv_atm")).alias("skew"),
                       ((pl.col("t").str.slice(0, 2).cast(pl.Int32) * 60 + pl.col("t").str.slice(2, 2).cast(pl.Int32) - 720) / 210).alias("tod"),
                       pl.col("gex").fill_null(0.0))
    F = ["tod", "z_open", "dd_hi", "z_30", "div", "dcr", "skew", "gex"]
    y = y.with_columns([pl.col(c).fill_null(0.0).fill_nan(0.0) for c in F])
    days = y["d"].unique().sort().to_list()
    N = len(WIN)
    X = np.stack([y.filter(pl.col("d") == d).select(F).to_numpy() for d in days])      # (天, 时刻, 特征)
    R = np.stack([y.filter(pl.col("d") == d)["ret"].to_numpy() for d in days])
    yrs = np.array([d.year for d in days])

    def fit(tr):
        """在训练天上从后往前拟合每个时刻的系数；返回 betas[n] 与标准化参数。"""
        mu, sd = X[tr].reshape(-1, len(F)).mean(0), X[tr].reshape(-1, len(F)).std(0) + 1e-9
        V = R[tr, N - 1].copy()
        betas = [None] * N
        for n in range(N - 2, -1, -1):
            Z = np.c_[np.ones(tr.sum()), (X[tr, n] - mu) / sd]
            yv = R[tr, n] - V
            lam = 5.0 * np.eye(Z.shape[1])
            lam[0, 0] = 0
            b = np.linalg.solve(Z.T @ Z + lam, Z.T @ yv)
            betas[n] = b
            sell = Z @ b >= 0
            V = np.where(sell, R[tr, n], V)
        return betas, mu, sd

    def apply(betas, mu, sd, te):
        out = []
        for k in np.flatnonzero(te):
            j = N - 1
            for n in range(N - 1):
                if np.r_[1.0, (X[k, n] - mu) / sd] @ betas[n] >= 0:
                    j = n
                    break
            out.append((R[k, j], R[k].mean(), R[k, WIN.index("1330")], j))
        return np.array(out)
    allo = []
    for Y in (2023, 2024, 2025, 2026):
        tr, te = yrs < Y, yrs == Y
        if tr.sum() < 30 or te.sum() == 0:
            continue
        o = apply(*fit(tr), te)
        allo.append(o)
        print(f"  {Y}: n {te.sum():3d}  LSM − 随机 {tstat(o[:, 0] - o[:, 1])}  LSM − 13:30 {tstat(o[:, 0] - o[:, 2])}  "
              f"中位卖出时刻 {WIN[int(np.median(o[:, 3]))]}")
    o = np.concatenate(allo)
    print(f"  合计: LSM − 随机 {tstat(o[:, 0] - o[:, 1])}  LSM − 13:30 {tstat(o[:, 0] - o[:, 2])}")
    print(f"  事后完美择时（每天窗口内最好时刻）− 随机：{tstat(R.max(1) - R.mean(1))}")


def p8(x):
    print("\nP8 分批 13:10 / 13:50 / 14:30 vs 单笔 13:30")
    w = wide(x, "ret").drop_nulls()
    tr = w.select(pl.mean_horizontal("1310", "1350", "1430")).to_series().to_numpy()
    one = w["1330"].to_numpy()
    for name, v in (("单笔 13:30", one), ("三批", tr)):
        print(f"  {name}: 均值 {v.mean():+.4f}  标准差 {v.std(ddof=1):.4f}  最差 {v.min():+.3f}  最差 5% 均值 {np.sort(v)[: max(1, len(v) // 20)].mean():+.3f}")
    print(f"  三批 − 单笔 {tstat(tr - one)}")


def main():
    x = load()
    print(f"面板：{x['d'].n_unique()} 个周五（{x['d'].min()} → {x['d'].max()}）× {x['t'].n_unique()} 个时刻")
    p2(x)
    p3(x)
    p4()
    p5(x)
    p6(x)
    p7(x)
    p8(x)


if __name__ == "__main__":
    main()
