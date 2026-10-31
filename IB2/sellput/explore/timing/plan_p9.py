"""专题二·深入 PLAN 的 P9（头脑风暴 6、11）：
  6  尾盘再平衡流：开盘 → 15:30 的收益 vs 15:30 → 16:00 收益（杠杆 ETF 按当天涨跌顺势调仓 → 正斜率）；IWM 1 分钟 K 线，2020 起
  11 跨市场：UVXY 盘中涨幅（波动冲击）、IWM 相对 SPY 的强弱，做实时触发，在真实期权面板上对随机择时配对比较
     VOLSPK = 12:00 起 UVXY 比 12:00 涨 ≥ 3% 就卖；RELWK = IWM 相对 SPY（自 12:00）弱 ≥ 0.3% 就卖；都到 15:30 不触发就 15:30
在 IB2/ 下运行：python -B sellput/explore/timing/plan_p9.py"""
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

import hive  # noqa: E402
from lowpoint import load_bars  # noqa: E402
from plan_eval import WIN, load, tstat, wide  # noqa: E402


def bars(sym: str, a: date, b: date) -> pl.DataFrame:
    return (hive.scan("ohlc_1m", sym, a, b)
            .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "close")
            .with_columns(pl.col("ts").dt.date().alias("d"), (pl.col("ts").dt.hour().cast(pl.Int32) * 60 + pl.col("ts").dt.minute()).alias("m"))
            .filter((pl.col("m") >= 12 * 60) & (pl.col("m") <= 15 * 60 + 30)).collect())


def p6():
    b = load_bars(date(2020, 1, 2), date(2026, 9, 30))
    g = (b.group_by("d").agg(pl.col("close").first().alias("o"), pl.col("close").filter(pl.col("m") == 930).first().alias("c1530"),
                             pl.col("close").filter(pl.col("m") == 960).first().alias("c16")).drop_nulls()
         .with_columns((pl.col("c1530") / pl.col("o")).log().alias("x"), (pl.col("c16") / pl.col("c1530")).log().alias("y")))
    for name, df in (("全部交易日", g), ("周五", g.filter(pl.col("d").dt.weekday() == 5))):
        X, Y = df["x"].to_numpy(), df["y"].to_numpy()
        Xc = X - X.mean()
        beta = (Xc * (Y - Y.mean())).sum() / (Xc ** 2).sum()
        se = math.sqrt(((Y - Y.mean() - beta * Xc) ** 2).sum() / (len(X) - 2) / (Xc ** 2).sum())
        print(f"  6 再平衡 {name}: n {len(X)}  斜率 {beta:+.4f}  t {beta / se:+.2f}")


def p11():
    x = load()
    keep = wide(x, "ret").drop_nulls()["d"]
    R = wide(x.filter(pl.col("d").is_in(keep.implode())), "ret")
    a, b = R["d"].min(), R["d"].max()
    mins = [int(t[:2]) * 60 + int(t[2:]) for t in WIN]
    px = {}
    for s in ("IWM", "SPY", "UVXY"):
        q = bars(s, a, b).filter(pl.col("m").is_in(mins))
        px[s] = {d: dict(zip(g["m"].to_list(), g["close"].to_list())) for (d,), g in q.group_by(["d"])}
    base = R.select(WIN).mean_horizontal().to_numpy()
    rr = R.select(WIN).to_numpy()
    days = R["d"].to_list()
    last = len(WIN) - 1

    def run(trig):
        out = []
        for k, d in enumerate(days):
            j = last
            for n in range(1, last):
                if trig(d, mins[n]):
                    j = n
                    break
            out.append(rr[k, j])
        return np.array(out)

    def g(s, d, m):
        return px[s].get(d, {}).get(m)

    def volspk(d, m):
        u0, u = g("UVXY", d, 720), g("UVXY", d, m)
        return u0 and u and u / u0 - 1 >= 0.03

    def relwk(d, m):
        i0, i, s0, s = g("IWM", d, 720), g("IWM", d, m), g("SPY", d, 720), g("SPY", d, m)
        return all((i0, i, s0, s)) and math.log(i / i0) - math.log(s / s0) <= -0.003
    for name, f in (("VOLSPK", volspk), ("RELWK", relwk)):
        r = run(f)
        print(f"  11 {name}: 选中 ret − 随机 {tstat(r - base)}")


if __name__ == "__main__":
    p6()
    p11()
