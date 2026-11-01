"""#121 第4轮 H7：只用周五当天的期权算 GEX（用户 2026-11-01："我们是周五下单，主要看周五那天的期权"）。

之前的墙 / flip 用前一日 IV、把 ≤ 45 / 120 天全部到期加总（build.py / futu.py）。这里每个周五、每个决策分钟 t（12:00 / 13:00 / 13:30 / 14:00 / 14:30）：
  IV  = 该分钟的盘中 NBBO 中间价（option_quote_1m）按该到期的平价远期反推；T = t → 到期日 16:00 的日历时间
  OI  = 当天 06:30 发布的持仓量（反映周四收盘；当天新开的 0DTE 看不到）
  两组到期分开算：e0 = 当天到期（周五到期），e1 = 周末后第一个到期（2024-04 起是周二，即我们卖的那组；之前多为周一）
  每组：净 GEX 曲线（put 记负、call 记正，同课程）在 S × [0.95, 1.05] 上的零点 flip、put wall / call wall（S ±5% 内 GEX 柱最高）、
        现价处的净 GEX 符号 pos、总 |GEX| gabs（美元，每 1% 波动）；另记 e0 的 gamma 加权磁心 mag（S ±2σ 内）
输出 out/friday.parquet（d, t, S, e0_*, e1_*）。在 IB2/ 下运行：uv run python -B sellput/explore/gex/friday.py"""
import math
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, gam, load_bars  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import hive  # noqa: E402
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.plugin.greeks import forward_from_cols, implied_vol  # noqa: E402

TS = (720, 780, 810, 840, 870)
GRID = np.linspace(0.95, 1.05, 201)


def prof(K, put, oi, iv, T, S, sd):
    sgn = np.where(put, -1.0, 1.0)
    g = lambda s: gam(s, K, iv, T) * oi * 100 * s * s * 0.01  # noqa: E731
    curve = np.array([(sgn * g(s)).sum() for s in S * GRID])
    cr = np.flatnonzero(np.sign(curve[:-1]) * np.sign(curve[1:]) < 0)
    flip = None
    if len(cr):
        k = cr[np.argmin(np.abs(GRID[cr] - 1))]
        x0, x1 = S * GRID[k], S * GRID[k + 1]
        flip = x0 + (x1 - x0) * (-curve[k]) / (curve[k + 1] - curve[k])
    g0 = g(S)
    near = np.abs(K / S - 1) <= 0.05
    bp = pl.DataFrame({"K": K[near & put], "g": g0[near & put]}).group_by("K").agg(pl.col("g").sum()).sort("g", descending=True)
    bc = pl.DataFrame({"K": K[near & ~put], "g": g0[near & ~put]}).group_by("K").agg(pl.col("g").sum()).sort("g", descending=True)
    w = g0 * (np.abs(np.log(K / S)) <= 2 * sd)
    return dict(flip=flip, pw=float(bp["K"][0]) if bp.height else None, cw=float(bc["K"][0]) if bc.height else None,
                pos=bool((sgn * g0).sum() > 0), net=float((sgn * g0).sum()), gabs=float(g0.sum()),
                mag=float((w * K).sum() / w.sum()) if w.sum() > 0 else None)


def main():
    px = daily("IWM").select("date", "close").sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    irx = {r[0]: r[1] / 100 for r in daily("^IRX").select("date", "close").iter_rows()}
    fr = [d for d in dts if date(2020, 2, 3) <= d <= spec.DATA_END and d.weekday() == 4]
    bars = load_bars("IWM", fr[0], fr[-1])
    s_at = {(d, m): c for d, m, c in bars.filter(pl.col("m").is_in(TS)).select("d", "m", "close").iter_rows()}
    rows = []
    months = sorted({(d.year, d.month) for d in fr})
    for (y, mo) in months:
        days = [d for d in fr if (d.year, d.month) == (y, mo)]
        a, b = days[0], days[-1]
        try:
            q = (hive.scan("option_quote_1m", "IWM", a, b)
                 .select(pl.col("timestamp").dt.date().alias("d"),
                         (pl.col("timestamp").dt.hour().cast(pl.Int32) * 60 + pl.col("timestamp").dt.minute()).alias("m"),
                         pl.col("expiration").str.to_date().alias("exp"), pl.col("strike").alias("K"),
                         (pl.col("right").str.slice(0, 1) == "P").alias("put"), "bid", "ask")
                 .filter(pl.col("d").is_in(days) & pl.col("m").is_in(TS) & ((pl.col("exp") - pl.col("d")).dt.total_days() <= 5))
                 .collect())
            oi = (hive.scan("option_oi", "IWM", a, b)
                  .select(pl.col("timestamp").dt.date().alias("d"), pl.col("expiration").str.to_date().alias("exp"),
                          pl.col("strike").alias("K"), (pl.col("right").str.slice(0, 1) == "P").alias("put"), pl.col("open_interest").alias("oi"))
                  .filter(pl.col("d").is_in(days) & (pl.col("oi") > 0)).collect())
        except FileNotFoundError:
            continue
        for d in days:
            i = dts.index(d)
            sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
            qd, od = q.filter(pl.col("d") == d), oi.filter(pl.col("d") == d)
            exps = sorted(qd["exp"].unique().to_list())
            if not exps or exps[0] != d or len(exps) < 2:
                continue
            e1 = exps[1]
            for t in TS:
                S = s_at.get((d, t))
                if S is None:
                    continue
                rec = dict(d=d, t=t, S=S, sd=sd, e1=e1)
                now = datetime.combine(d, time(t // 60, t % 60))
                for tag, E in (("e0", d), ("e1", e1)):
                    g = qd.filter((pl.col("m") == t) & (pl.col("exp") == E)).unique(["K", "put"], keep="last").sort("K")
                    T = max((datetime.combine(E, time(16)) - now).total_seconds(), 600) / 86400 / 365
                    if g.height < 10:
                        continue
                    df = math.exp(-irx.get(dts[i - 1], 0.02) * T)
                    K, put, bb, aa = g["K"].to_numpy(), g["put"].to_numpy(), g["bid"].to_numpy(), g["ask"].to_numpy()
                    F = forward_from_cols(K, ~put, bb, aa, df)
                    if not np.isfinite(F):
                        continue
                    ok = (bb > 0) & (aa > bb) & (np.abs(K / F - 1) <= 0.08)
                    iv = np.full(len(K), np.nan)
                    iv[ok] = implied_vol(((bb + aa) / 2)[ok] / df, F, K[ok], T, ~put[ok])
                    j = (g.with_columns(pl.Series("iv", iv)).filter(pl.col("iv").is_finite() & (pl.col("iv") > 0.02) & (pl.col("iv") < 4))
                         .join(od.filter(pl.col("exp") == E).select("K", "put", "oi"), on=["K", "put"], how="inner"))
                    if j.height < 6:
                        continue
                    p = prof(j["K"].to_numpy(), j["put"].to_numpy(), j["oi"].to_numpy().astype(float), j["iv"].to_numpy(), T, S, sd)
                    rec |= {f"{tag}_{k}": v for k, v in p.items()} | {f"{tag}_F": F}
                rows.append(rec)
        print(y, mo, len(rows), flush=True)
    pl.DataFrame(rows).write_parquet(OUT / "friday.parquet")


if __name__ == "__main__":
    main()
