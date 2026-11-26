"""#121 第4轮 H1：大盘 GEX 定"盘中回归 / 延续"的状态，能不能告诉周五午后何时卖 put、以及持有期风险？（研究层）

旧探索只用 IWM 自己的 gex_n（净 / 总，−1…1）的正负号，回归检验在 14:00 一个点（t −1.4，按 GEX 分组一样）。
做市商的 gamma 主要在 SPX / SPY，IWM 的盘中流跟大盘走；这里改用大盘的净美元 gamma 水平，按时间序列分位（只用过去 252 天，因果）分状态。
  净 GEX（每 1% 波动的美元 gamma，客户买 put、卖 call 的惯例：call +、put −）= Σ sgn × OI × Γ(前收) × 100 × S² × 1%，到期 ≤ 45 天。
  标的：SPY（2020 起全有）、SPX + SPXW（2021 年 EOD 报价全为 0，只用 2022 起）、IWM。
结果（IWM 1 分钟 K 线，σd = 20 日已实现日波动）：
  vr      当天 30 分钟收益方差 / (30 × 1 分钟收益方差)：< 1 = 盘中回归
  rng     ln(日内高 / 低) / σd
  dd14    14:00 离日内高点的回撤（σd·√f 单位）；r14   14:00 → 15:55 的收益 / σd（回归：dd14 越深 r14 越高 = 斜率负）
  hold    周五 13:30 → 周二收盘的收益 / σd；mon   周五 13:30 → 周一收盘的最差
  ret     专题二面板（panel2，市价单、不设门槛）的 13:30 每笔收益率；ret_best − ret_1330 = 当天择时的潜力
输出 out/regime.parquet。在 IB2/ 下运行：uv run python -B sellput/explore/gex/regime.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, gam, load_bars, ols_cluster  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

TIMING = IB2 / "sellput/explore/timing/out"


def net_gex(sym: str, closes: dict) -> pl.DataFrame:
    ch = pl.read_parquet(Path(OUT) / f"chain_{sym}.parquet")
    out = []
    for (d,), g in ch.group_by(["d"]):
        S = closes.get(d)
        if S is None:
            continue
        T = (np.array([(e - d).days for e in g["exp"].to_list()]) + 0.5) / 365
        G = gam(S, g["K"].to_numpy(), g["iv"].to_numpy(), T) * g["oi"].to_numpy() * 100 * S * S * 0.01
        sgn = np.where(g["put"].to_numpy(), -1.0, 1.0)
        near = T * 365 <= 7.5
        out.append(dict(d=d, net=float((sgn * G).sum()), tot=float(G.sum()), net7=float((sgn * G * near).sum())))
    return pl.DataFrame(out).sort("d")


def pctl(s: pl.Series) -> pl.Series:
    v = s.to_numpy()
    return pl.Series([float((v[max(0, i - 252):i] < v[i]).mean()) if i >= 60 else None for i in range(len(v))])


def main():
    a, b = date(2020, 2, 3), spec.DATA_END
    iwm = daily("IWM").select("date", "close").sort("date")
    dts, cl = iwm["date"].to_list(), iwm["close"].to_numpy()
    def prevclose(tk):
        c = dict(daily(tk).select("date", "close").iter_rows())
        return {dts[i]: c[dts[i - 1]] for i in range(1, len(dts)) if dts[i - 1] in c}
    g = {}
    for sym, tk in (("SPY", "SPY"), ("IWM", "IWM"), ("SPXW", "^GSPC"), ("SPX", "^GSPC")):
        x = net_gex(sym, prevclose(tk))
        g[sym] = x.rename({"net": f"net_{sym}", "tot": f"tot_{sym}", "net7": f"net7_{sym}"})
    spx = (g["SPXW"].join(g["SPX"], on="d", how="full", coalesce=True)
           .select("d", (pl.col("net_SPXW").fill_null(0) + pl.col("net_SPX").fill_null(0)).alias("net_SPXall"))
           .filter(pl.col("d") >= date(2022, 1, 1)))
    reg = g["SPY"].join(g["IWM"], on="d", how="left").join(spx, on="d", how="left").sort("d")
    reg = reg.with_columns(pctl(reg["net_SPY"]).alias("q_SPY"), pctl(reg["net_IWM"]).alias("q_IWM"),
                           (pl.col("net_SPY") / pl.col("tot_SPY")).alias("n_SPY"), (pl.col("net_IWM") / pl.col("tot_IWM")).alias("n_IWM"))
    sp = reg.filter(pl.col("net_SPXall").is_not_null())
    reg = reg.join(sp.select("d", pctl(sp["net_SPXall"]).alias("q_SPX")), on="d", how="left")

    bars = load_bars("IWM", a, b)
    by = {k[0]: x for k, x in bars.group_by(["d"])}
    rows = []
    for i, d in enumerate(dts):
        if d < a or d > b or d not in by or i < 21:
            continue
        x = by[d].sort("m")
        if x.height < 300:
            continue
        m, h, l, c = (x[k].to_numpy() for k in ("m", "high", "low", "close"))
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        r1 = np.diff(np.log(c))
        r30 = np.diff(np.log(c[::30]))
        r = dict(d=d, fri=d.weekday() == 4, sd=sd, vr=float(r30.var() / (30 * r1.var())) if r1.var() > 0 else None,
                 rng=math.log(h.max() / l.min()) / sd)
        j14, j55, j1330 = (np.flatnonzero(m == t) for t in (840, 955, 810))
        if len(j14) and len(j55):
            k = int(j14[0])
            r["dd14"] = math.log(c[k] / h[: k + 1].max()) / (sd * math.sqrt((m[k] - 570) / 390))
            r["r14"] = math.log(c[int(j55[0])] / c[k]) / sd
        if r["fri"] and len(j1330) and i + 2 < len(dts):
            S = float(c[int(j1330[0])])
            r["hold"] = math.log(cl[i + 2] / S) / sd
            r["mon"] = math.log(cl[i + 1] / S) / sd
        rows.append(r)
    y = pl.DataFrame(rows).join(reg, on="d", how="left")
    p = [pl.read_parquet(f).select("d", pl.col("t"), "ret") for f in sorted(TIMING.glob("p2_1[2-5][0-5]0.parquet"))]
    if p:
        p = pl.concat(p).filter((pl.col("t") >= "1200") & (pl.col("t") <= "1530"))
        pp = p.group_by("d").agg(pl.col("ret").filter(pl.col("t") == "1330").first().alias("ret"),
                                 pl.col("ret").max().alias("ret_best"), pl.col("ret").mean().alias("ret_avg"),
                                 pl.col("ret").filter(pl.col("t") == "1530").first().alias("ret_1530"))
        y = y.join(pp, on="d", how="left")
    y.write_parquet(Path(OUT) / "regime.parquet")

    print("相关（全部交易日）：", y.select(pl.corr("q_SPY", "q_IWM").alias("a"), pl.corr("q_SPY", "q_SPX").alias("b")).row(0))
    for qn in ("q_SPY", "q_SPX", "q_IWM"):
        s = y.filter(pl.col(qn).is_not_null()).with_columns(
            pl.when(pl.col(qn) < 1 / 3).then(pl.lit("低")).when(pl.col(qn) < 2 / 3).then(pl.lit("中")).otherwise(pl.lit("高")).alias("档"))
        print(f"\n===== 按 {qn} 三档（过去 252 天分位）=====")
        for nm, ss in (("全部交易日", s), ("周五", s.filter(pl.col("fri")))):
            print(f" [{nm}]")
            print(ss.group_by("档").agg(pl.len().alias("n"), pl.col("vr").mean().round(3), pl.col("rng").mean().round(2),
                                       pl.col("hold").mean().round(3), pl.col("hold").std().round(3).alias("hold_sd"),
                                       (pl.col("hold") < -1.5).mean().round(3).alias("hold<-1.5"),
                                       pl.col("mon").quantile(0.05).round(2).alias("mon_p5"),
                                       pl.col("ret").mean().round(4), pl.col("ret").quantile(0.05).round(3).alias("ret_p5"),
                                       (pl.col("ret_best") - pl.col("ret_avg")).mean().round(4).alias("潜力"),
                                       (pl.col("ret_1530") - pl.col("ret")).mean().round(4).alias("1530-1330"))
                  .sort("档").to_pandas().to_string(index=False))
            q = ss.drop_nulls(["dd14", "r14"])
            for lab, qq in q.group_by("档"):
                X, Y = qq["dd14"].to_numpy(), qq["r14"].to_numpy()
                bt, tt = ols_cluster(Y, X[:, None], [np.array([k]) for k in range(len(Y))])
                print(f"   {lab[0]}：14:00 回撤 → 尾盘收益 斜率 {bt[1]:+.3f}（t {tt[1]:+.2f}，n {len(Y)}）")
            q = ss.drop_nulls([qn, "vr"])
            bt, tt = ols_cluster(q["vr"].to_numpy(), q[qn].to_numpy()[:, None], [np.array([k]) for k in range(q.height)])
            print(f"   vr ~ 分位 斜率 {bt[1]:+.3f}（t {tt[1]:+.2f}）")


if __name__ == "__main__":
    main()
