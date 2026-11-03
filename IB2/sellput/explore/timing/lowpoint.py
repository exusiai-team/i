"""专题二·深入：周五能否实时择时，让开仓点落在当天相对低的位置？（只用标的 1 分钟 K 线：真实成交价，不涉及期权合成）

基准：价格若是随机游走，任何实时停止规则的平均开仓价都等于窗口内随机挑一个时刻（可选停止定理），
所以"择时本事" = 规则的开仓点 − 窗口内随机时刻的期望，不和某个固定时刻比。窗口 12:00–15:30（午后平台，见 IWM.md 第 4 节）。
度量（每个周五一个值，跨周的 t 统计量即按日聚类）：
  pct    开仓价在窗口全部分钟收盘价里的百分位（0 = 窗口最低）；随机时刻期望 ≈ 0.5
  to_E   ln(开仓价 / 到期日收盘) / σd：越大 = 开仓价相对到期越高 = 对卖 put 越不利；减去窗口内各分钟的均值 = 本事（负 = 有本事）
  到期 = 两个交易日后（周五 → 周二，同 iwm_fri2）；σd = 截至前一交易日的 20 日已实现日波动
规则（全部只用截至当分钟的数据，参数事先写定，不扫）：
  FIX     13:30
  DIP     第一次离窗口内（自开盘）高点回撤 ≥ 1 × σd·√f
  BNC     先回撤 ≥ 0.75 σd·√f，再从回撤后的最低点反弹 ≥ 0.25 σd·√(30/390)（追踪式买点：确认止跌）
  VWAP    第一次低于开盘以来 VWAP 0.75 σd·√f
  SEC     秘书问题：先看窗口前 37%（12:00–13:17），之后第一次跌破这段的最低价就开
  GEX     开盘前净 gamma > 0（做市商 long gamma，盘中倾向回归）用 DIP，否则（倾向延续）等到 15:30
  所有触发型到 15:30 没触发就 15:30 开。
另做直接检验：14:00 时的回撤 dd 对 "14:00 → 15:30" 与 "14:00 → 到期收盘" 收益的回归斜率，按净 gamma 正负分组（回归 = 反转）。
输出 out/lowpoint.parquet。在 IB2/ 下运行：python -B sellput/explore/timing/lowpoint.py"""
import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hive  # noqa: E402
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402
from features import walls  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
W0, W1 = 12 * 60, 15 * 60 + 30            # 窗口（距午夜分钟）
H = 2                                     # 到期 = 两个交易日后
RULES = ("FIX", "DIP", "BNC", "VWAP", "SEC", "GEX")


def load_bars(a: date, b: date) -> pl.DataFrame:
    return (hive.scan("ohlc_1m", "IWM", a, b)
            .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "high", "low", "close", "volume")
            .with_columns(pl.col("ts").dt.date().alias("d"), (pl.col("ts").dt.hour().cast(pl.Int32) * 60 + pl.col("ts").dt.minute()).alias("m"))
            .filter((pl.col("m") > 9 * 60 + 30) & (pl.col("m") <= 16 * 60)).collect().sort("ts"))


def decide(m, c, h, l, v, sd, gex):
    """返回各规则的开仓下标（在当天数组里）。"""
    f = (m - 9 * 60 - 30) / 390
    u = sd * np.sqrt(f)
    hi = np.maximum.accumulate(h)
    vw = np.cumsum(v * (h + l + c) / 3) / np.maximum(np.cumsum(v), 1)
    win = np.flatnonzero((m >= W0) & (m <= W1))
    last = win[-1]
    out = {"FIX": int(np.flatnonzero(m == 13 * 60 + 30)[0]) if (m == 13 * 60 + 30).any() else last}

    def first(cond):
        j = win[cond[win]]
        return int(j[0]) if len(j) else last
    dd = np.log(c / hi) / u
    out["DIP"] = first(dd <= -1.0)
    # BNC：回撤到 −0.75 之后，从其后的最低点反弹 0.25 σd·√(30/390)
    bounce = sd * math.sqrt(30 / 390) * 0.25
    armed, lo, pick = False, np.inf, last
    for j in win:
        if not armed and dd[j] <= -0.75:
            armed, lo = True, c[j]
        if armed:
            lo = min(lo, c[j])
            if math.log(c[j] / lo) >= bounce:
                pick = int(j)
                break
    out["BNC"] = pick
    out["VWAP"] = first(np.log(c / vw) / u <= -0.75)
    k = win[: int(len(win) * 0.37)]
    ref = c[k].min() if len(k) else np.inf
    rest = win[int(len(win) * 0.37):]
    j = rest[c[rest] < ref]
    out["SEC"] = int(j[0]) if len(j) else last
    out["GEX"] = out["DIP"] if (gex is not None and gex > 0) else last
    return out, win


def main():
    px = daily("IWM").select("date", "close").sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    a, b = date(2020, 2, 1), spec.DATA_END
    bars = load_bars(a, b)
    irx = daily("^IRX").select("date", pl.col("close").alias("irx")).sort("date")
    fr = [d for d in dts if a <= d <= b and d.weekday() == 4]
    rows, reg = [], []
    by = {k[0]: g for k, g in bars.group_by(["d"])}
    for d in fr:
        i = dts.index(d)
        if i + H >= len(dts) or d not in by or i < 21:
            continue
        g = by[d].sort("m")
        m, c, h, l, v = (g[k].to_numpy() for k in ("m", "close", "high", "low", "volume"))
        if len(m) < 300:
            continue
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        CE = float(cl[i + H])
        try:
            rate = float(irx.filter(pl.col("date") <= dts[i - 1])["irx"][-1]) / 100
            gex = walls(d, dts[i - 1], rate).get("gex_n")
        except Exception:
            gex = None
        pick, win = decide(m, c, h, l, v, sd, gex)
        cw = c[win]
        toE = np.log(cw / CE) / sd
        base_toE = float(toE.mean())
        for r, j in pick.items():
            rows.append(dict(d=d, rule=r, gex=gex, pct=float((cw < c[j]).mean()),
                             toE=math.log(c[j] / CE) / sd - base_toE, minute=int(m[j])))
        j14 = np.flatnonzero(m == 14 * 60)
        if len(j14):
            j14 = int(j14[0])
            u = sd * math.sqrt((m[j14] - 570) / 390)
            reg.append(dict(d=d, gex=gex, dd=math.log(c[j14] / np.maximum.accumulate(h)[j14]) / u,
                            zo=math.log(c[j14] / c[0]) / u,
                            r_1530=math.log(c[np.flatnonzero(m == W1)[0]] / c[j14]) / sd if (m == W1).any() else None,
                            r_E=math.log(CE / c[j14]) / sd))
    x = pl.DataFrame(rows)
    x.write_parquet(OUT / "lowpoint.parquet")
    x = x.with_columns(pl.when(pl.col("d") <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")).alias("seg"),
                       pl.when(pl.col("d") < date(2024, 4, 19)).then(pl.lit("2020-24")).otherwise(pl.lit("24-26")).alias("era"))
    print(f"{x['d'].n_unique()} 个周五（{x['d'].min()} → {x['d'].max()}），窗口 12:00–15:30")
    print("\n规则：开仓价百分位（随机 ≈ 0.50）、相对到期收盘的本事 toE（日σ，负 = 开得比随机低）、t 值")

    def summ(df, by):
        return (df.group_by(by).agg(pl.len().alias("n"), pl.col("pct").mean().round(3).alias("pct"),
                                    pl.col("toE").mean().round(4).alias("toE"),
                                    (pl.col("toE").mean() / pl.col("toE").std() * pl.len().sqrt()).round(2).alias("t"),
                                    pl.col("minute").median().alias("med_min")).sort(by))
    print(summ(x, ["rule"]))
    print(summ(x, ["era", "rule"]))
    print(summ(x.filter(pl.col("gex").is_not_null()).with_columns((pl.col("gex") > 0).alias("gex_pos")), ["gex_pos", "rule"]))
    r = pl.DataFrame(reg).drop_nulls()
    print("\n反转检验：14:00 回撤 dd（σ 单位）对后续收益（日σ）的 OLS 斜率；负 = 跌了会弹回")
    for name, df in (("全部", r), ("GEX > 0", r.filter(pl.col("gex") > 0)), ("GEX ≤ 0", r.filter(pl.col("gex") <= 0))):
        for y in ("r_1530", "r_E"):
            X, Y = df["dd"].to_numpy(), df[y].to_numpy()
            Xc = X - X.mean()
            beta = float((Xc * (Y - Y.mean())).sum() / (Xc ** 2).sum())
            res = Y - Y.mean() - beta * Xc
            se = math.sqrt((res ** 2).sum() / (len(X) - 2) / (Xc ** 2).sum())
            print(f"  {name:8s} {y:7s} n {len(X):4d}  斜率 {beta:+.3f}  t {beta / se:+.2f}")


if __name__ == "__main__":
    main()
