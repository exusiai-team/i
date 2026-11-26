"""专题二：每个周五 × 决策分钟的状态特征，只用截至该分钟可见的数据（研究层；成交与损益另由 sweep.py 经引擎产出）。

日内（富途 IWM 1 分钟 K 线，time_key = 该分钟结束，美东）。σd = IWM 截至前一交易日的 20 日已实现日波动（盘前已知），
f = 开盘后已过的分钟 / 390；"σ 单位" = 除以 σd·√f（同一段时间的正常波动）：
  z_open   ln(S / 开盘)            z_prev  ln(S / 前收) / σd      z_vwap  ln(S / 开盘以来 VWAP)
  dd_hi    ln(S / 日内最高)        up_lo   ln(S / 日内最低)        pos     (S − 低) / (高 − 低)
  z_30     ln(S / 30 分钟前) / (σd·√(30/390))
持仓量（ThetaData option_oi：当天 06:30 发布、反映前一交易日；配前一交易日 EOD 中间价反推的 IV 与平价远期 F0，盘前已知）：
  做市商惯例同旧 gex.py（客户卖 call、买 put：call +γ、put −γ），只看 ≤ 7 个日历日到期（含本周二到期）：
  pwall    F0 以下 put 美元 gamma（OI × Γ(F0) × S²）最大的行权价   cwall  F0 以上 call 的同样
  gex_n    净 gamma / 总 gamma（−1 … 1）                         flip   零 gamma 价位（F0 ±10% 内找不到为空）
  决策分钟：d_pw = ln(S / pwall) / σd、d_cw、d_flip 同理（日 σ 单位）
输出 out/features.parquet（d, t, 各特征）。在 IB2/ 下运行：python -B sellput/explore/timing/features.py"""
import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))

import hive  # noqa: E402
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.plugin.greeks import forward_from_cols, implied_vol  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
TIMES = [f"{h:02d}:{m:02d}" for h in range(10, 16) for m in range(0, 60, 10) if (h, m) <= (15, 30)]
GRID = np.linspace(0.90, 1.10, 201)


def fridays() -> list[date]:
    return sorted({d for p in OUT.glob("trades_*.parquet")
                   for d in pl.read_parquet(p).filter(pl.col("tag").str.contains("fri2"))["opened"].dt.date().to_list()}
                  | {d for p in OUT.glob("trades_mkt_*.parquet")
                     for d in pl.read_parquet(p).filter(pl.col("tag").str.contains("fri2"))["opened"].dt.date().to_list()})


def bars(a: date, b: date) -> pl.DataFrame:
    return (hive.scan("ohlc_1m", "IWM", a, b)
            .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "open", "high", "low", "close", "volume")
            .with_columns(pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.strftime("%H:%M").alias("hm"))
            .filter((pl.col("hm") > "09:30") & (pl.col("hm") <= "16:00")).collect().sort("ts"))


def intraday(day: pl.DataFrame, prevc: float, sd: float) -> list[dict]:
    hm = day["hm"].to_list()
    c, h, l, v = (day[k].to_numpy() for k in ("close", "high", "low", "volume"))
    tp = (h + l + c) / 3
    o = float(day["open"][0])
    cv, cpv = np.cumsum(v), np.cumsum(v * tp)
    hi, lo = np.maximum.accumulate(h), np.minimum.accumulate(l)
    out = []
    for t in TIMES:
        if t not in hm:
            continue
        i = hm.index(t)
        S, f = float(c[i]), (i + 1) / 390
        u = sd * math.sqrt(f)
        j = hm.index(_minus(t, 30)) if _minus(t, 30) in hm else None
        out.append(dict(t=t.replace(":", ""), S=S,
                        z_open=math.log(S / o) / u, z_prev=math.log(S / prevc) / sd,
                        z_vwap=math.log(S / (cpv[i] / cv[i])) / u if cv[i] > 0 else None,
                        dd_hi=math.log(S / hi[i]) / u, up_lo=math.log(S / lo[i]) / u,
                        pos=(S - lo[i]) / (hi[i] - lo[i]) if hi[i] > lo[i] else 0.5,
                        z_30=math.log(S / c[j]) / (sd * math.sqrt(30 / 390)) if j is not None else None))
    return out


def _minus(t: str, m: int) -> str:
    h, mm = map(int, t.split(":"))
    x = h * 60 + mm - m
    return f"{x // 60:02d}:{x % 60:02d}"


def gamma(F, K, sig, T):
    s = sig * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * s * s) / s
    return np.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (F * s)


def walls(d: date, prev: date, rate: float) -> dict:
    oi = (hive.scan("option_oi", "IWM", d, d)
          .filter((pl.col("timestamp").dt.date() == d) & (pl.col("open_interest") > 0))
          .select(pl.col("expiration").str.to_date(), "strike", pl.col("right").str.slice(0, 1), pl.col("open_interest").alias("oi"))
          .filter((pl.col("expiration") >= d) & (pl.col("expiration") <= d + timedelta(days=7))).collect())
    eod = (hive.scan("option_eod", "IWM", prev, prev)
           .filter(pl.col("created").dt.date() == prev)
           .select(pl.col("expiration").str.to_date(), "strike", pl.col("right").str.slice(0, 1), "bid", "ask")
           .filter((pl.col("expiration") >= d) & (pl.col("expiration") <= d + timedelta(days=7))).collect())
    if not oi.height or not eod.height:
        return {}
    rows, F0 = [], None
    for (E,), g in eod.sort("expiration", "strike").group_by(["expiration"], maintain_order=True):
        T = max((E - prev).days, 0.5) / 365
        df = math.exp(-rate * T)
        K, call, b, a = g["strike"].to_numpy(), (g["right"] == "C").to_numpy(), g["bid"].to_numpy(), g["ask"].to_numpy()
        F = forward_from_cols(K, call, b, a, df)
        if not np.isfinite(F):
            continue
        F0 = F if F0 is None else F0
        ok = (b > 0) & (a > b)
        iv = np.full(len(K), np.nan)
        iv[ok] = implied_vol(((b + a) / 2)[ok] / df, F, K[ok], T, call[ok])
        rows.append(g.with_columns(pl.Series("iv", iv), pl.lit(T).alias("T")))
    if F0 is None:
        return {}
    j = oi.join(pl.concat(rows), on=["expiration", "strike", "right"], how="inner").filter(pl.col("iv").is_finite())
    K, sig, T, n = (j[k].to_numpy() for k in ("strike", "iv", "T", "oi"))
    sgn = np.where((j["right"] == "C").to_numpy(), 1.0, -1.0)
    G0 = gamma(F0, K, sig, T) * n * F0 * F0
    curve = np.array([(sgn * gamma(F0 * x, K, sig, T) * n).sum() for x in GRID])
    cross = np.flatnonzero(np.sign(curve[:-1]) * np.sign(curve[1:]) < 0)
    flip = None
    if len(cross):
        k = cross[np.argmin(np.abs(GRID[cross] - 1))]
        x0, x1, y0, y1 = GRID[k], GRID[k + 1], curve[k], curve[k + 1]
        flip = F0 * (x0 + (x1 - x0) * (-y0) / (y1 - y0))
    by = pl.DataFrame({"K": K, "g": G0, "put": sgn < 0}).group_by("K", "put").agg(pl.col("g").sum())
    pw = by.filter(pl.col("put") & (pl.col("K") < F0)).sort("g", descending=True)
    cw = by.filter(~pl.col("put") & (pl.col("K") > F0)).sort("g", descending=True)
    return dict(F0=F0, pwall=float(pw["K"][0]) if pw.height else None, cwall=float(cw["K"][0]) if cw.height else None,
                gex_n=float((sgn * G0).sum() / G0.sum()), flip=flip)


def main():
    days = fridays()
    px = daily("IWM").select("date", "close").sort("date")
    irx = daily("^IRX").select("date", pl.col("close").alias("irx")).sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    b = bars(days[0] - timedelta(days=1), days[-1])
    rows = []
    for d in days:
        i = dts.index(d)
        prev, prevc = dts[i - 1], float(cl[i - 1])
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        rate = float(irx.filter(pl.col("date") <= prev)["irx"][-1]) / 100
        w = walls(d, prev, rate)
        day = b.filter(pl.col("d") == d)
        if not day.height:
            continue
        for r in intraday(day, prevc, sd):
            S = r["S"]
            lg = (lambda k: math.log(S / w[k]) / sd if w.get(k) else None)
            rows.append(dict(d=d, sd=sd, **r, **w, d_pw=lg("pwall"), d_cw=lg("cwall"), d_flip=lg("flip")))
    df = pl.DataFrame(rows)
    df.write_parquet(OUT / "features.parquet")
    print(df.shape, df["d"].n_unique(), "周五")
    print(df.filter(pl.col("t") == "1330").select("d", "S", "F0", "pwall", "cwall", "flip", "gex_n", "d_pw", "z_open", "dd_hi").tail(12))


if __name__ == "__main__":
    main()
