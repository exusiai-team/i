"""#121 第4轮（gamma wall / GEX）：逐日的持仓量 × IV 链表，供 levels.py / regime.py 在任意价位、任意时刻重算 gamma。

每个交易日 d 一行一合约：d 当天 06:30 发布的持仓量（反映前一交易日）配前一交易日 EOD 中间价反推的 IV（盘前都已知）。
只留到期 ≤ 45 个日历日（环境变量 GEX_DTE=120 改成 ≤ 120 天，输出 chain120_<SYM>）、行权价在前一日平价远期 ±20% 内、OI > 0、IV 算得出的合约。
输出 out/chain_<SYM>.parquet：d, exp, K, put, oi, iv, F0（前一日该到期的平价远期）。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/build.py IWM SPY SPXW SPX QQQ"""
import math
import os
import sys
from datetime import date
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
MAX_DTE = int(os.environ.get("GEX_DTE", 45))


def year(sym: str, y: int, cal: list[date], irx: dict) -> pl.DataFrame:
    a, b = date(y, 1, 1), date(y, 12, 31)
    prev = {cal[i]: cal[i - 1] for i in range(1, len(cal))}
    oi = (hive.scan("option_oi", sym, a, b)
          .filter(pl.col("open_interest") > 0)
          .select(pl.col("timestamp").dt.date().alias("d"), pl.col("expiration").str.to_date().alias("exp"),
                  pl.col("strike").alias("K"), (pl.col("right").str.slice(0, 1) == "P").alias("put"),
                  pl.col("open_interest").alias("oi"))
          .filter(((pl.col("exp") - pl.col("d")).dt.total_days() <= MAX_DTE) & (pl.col("exp") >= pl.col("d")))
          .collect())
    pa = prev.get(cal[next(i for i, x in enumerate(cal) if x >= a)], a)
    eod = (hive.scan("option_eod", sym, pa, b)
           .select(pl.col("created").dt.date().alias("p"), pl.col("expiration").str.to_date().alias("exp"),
                   pl.col("strike").alias("K"), (pl.col("right").str.slice(0, 1) == "P").alias("put"), "bid", "ask")
           .filter((pl.col("p") >= pa) & (pl.col("p") <= b)
                   & ((pl.col("exp") - pl.col("p")).dt.total_days() <= MAX_DTE + 4) & (pl.col("exp") >= pl.col("p")))
           .collect())
    parts = []
    for (p, E), g in eod.sort("p", "exp", "K").group_by(["p", "exp"], maintain_order=True):
        T = max((E - p).days, 0.25) / 365
        df = math.exp(-irx.get(p, 0.02) * T)
        K, put, bb, aa = g["K"].to_numpy(), g["put"].to_numpy(), g["bid"].to_numpy(), g["ask"].to_numpy()
        F = forward_from_cols(K, ~put, bb, aa, df)
        if not np.isfinite(F):
            continue
        ok = (bb > 0) & (aa > bb) & (np.abs(K / F - 1) <= 0.20)
        if not ok.any():
            continue
        iv = implied_vol(((bb + aa) / 2)[ok] / df, F, K[ok], T, ~put[ok])
        parts.append(pl.DataFrame({"p": [p] * int(ok.sum()), "exp": [E] * int(ok.sum()), "K": K[ok], "put": put[ok],
                                   "iv": iv, "F0": [F] * int(ok.sum())}))
    if not parts:
        return pl.DataFrame()
    ivt = pl.concat(parts).filter(pl.col("iv").is_finite() & (pl.col("iv") > 0.01) & (pl.col("iv") < 4))
    pm = pl.DataFrame({"d": list(prev), "p": list(prev.values())})
    return (oi.join(pm, on="d").join(ivt, on=["p", "exp", "K", "put"], how="inner")
            .select("d", "exp", "K", "put", "oi", "iv", "F0").sort("d", "exp", "K", "put"))


def main(syms):
    OUT.mkdir(exist_ok=True)
    cal = [d for d in daily("IWM")["date"].to_list() if d <= spec.DATA_END]
    irx = {r[0]: r[1] / 100 for r in daily("^IRX").select("date", "close").iter_rows()}
    for s in syms:
        out = []
        for y in range(2020, spec.DATA_END.year + 1):
            try:
                t = year(s, y, cal, irx)
            except FileNotFoundError as e:
                print(s, y, e)
                continue
            print(s, y, t.height, t["d"].n_unique() if t.height else 0, flush=True)
            out.append(t)
        pl.concat(out).write_parquet(OUT / (f"chain_{s}.parquet" if MAX_DTE == 45 else f"chain{MAX_DTE}_{s}.parquet"))


if __name__ == "__main__":
    main(sys.argv[1:] or ["IWM"])
