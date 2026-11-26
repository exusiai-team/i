"""Compare SOXL bars across IB (local), Futu ohlc_1m and yfinance daily."""

import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "download"))
import hive
import yfdata
from paths import LOCAL

COLS = ["open", "high", "low", "close"]


def futu():
    d = hive.read("ohlc_1m", "SOXL", date(2024, 1, 1), date(2026, 10, 31))
    # Futu labels a bar by its end minute; shift to start-labelled like IB.
    return d.select(
        (pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S") - pl.duration(minutes=1)).alias("t"),
        *COLS,
        "volume",
    )


def diff(a, b, key, tag):
    j = a.join(b, on=key, suffix="_b")
    print(f"\n== {tag}: {j.height} rows matched (a={a.height}, b={b.height})")
    for c in COLS + (["volume"] if "volume" in a.columns and "volume" in b.columns else []):
        e = (j[c] - j[f"{c}_b"]).abs()
        rel = e / j[f"{c}_b"].abs()
        print(
            f"  {c:6s} exact(<0.005)={(e < 0.005).mean():.4f}  "
            f"median|d|={e.median():.4g}  max|d|={e.max():.4g}  median rel={rel.median():.2e}"
        )
    return j


def main():
    ib1d = hive.read("ib_1d", "SOXL", root=LOCAL).select("date", *COLS, "volume")
    yf = yfdata.daily("SOXL").select("date", *COLS, pl.col("volume").cast(pl.Float64))
    f = futu()

    # Futu RTH daily: 09:30 start .. 15:59 start.
    rth = f.filter(
        (pl.col("t").dt.time() >= pl.time(9, 30)) & (pl.col("t").dt.time() < pl.time(16, 0))
    )
    fd = (
        rth.sort("t")
        .group_by(pl.col("t").dt.date().alias("date"))
        .agg(
            pl.col("open").first(),
            pl.col("high").max(),
            pl.col("low").min(),
            pl.col("close").last(),
            pl.col("volume").sum(),
        )
    )

    j = diff(ib1d, yf, "date", "IB 1d vs yfinance daily")
    bad = j.filter((pl.col("open") - pl.col("open_b")).abs() > 0.05)
    print(bad.head(8))
    diff(ib1d, fd, "date", "IB 1d vs Futu 1m->RTH daily")
    diff(yf, fd, "date", "yfinance daily vs Futu 1m->RTH daily")

    ib1m = hive.read("ib_1m", "SOXL", root=LOCAL).select(
        pl.col("date").dt.replace_time_zone(None).alias("t"), *COLS, "volume"
    )
    j = diff(ib1m, f, "t", "IB 1m vs Futu 1m (2026-08 RTH)")
    j = j.with_columns((pl.col("close") - pl.col("close_b")).abs().alias("dc"))
    print(j.sort("dc", descending=True).head(5))
    # Is Futu shifted vs IB? Try lag -1/+1 on close.
    for lag in (-1, 1):
        g = f.with_columns(pl.col("t") + pl.duration(minutes=lag))
        jj = ib1m.join(g, on="t", suffix="_b")
        print(f"  lag {lag:+d}: close exact={((jj['close'] - jj['close_b']).abs() < 0.005).mean():.4f}")


if __name__ == "__main__":
    main()
