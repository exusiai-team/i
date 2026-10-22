"""as-of 的 group_by：5 列键 vs 打包成一个 Int64 键，内存里同一张表上比（不含读文件）。用法：python -B bench_gb.py SPY 2026-04"""
import sys
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl as T  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

sym, ym = sys.argv[1], sys.argv[2]
y, m = map(int, ym.split("-"))
a = date(y, m, 1)
z = mk._month_end(a)
ms = (dtime(13, 30), dtime(15, 50))
p = mk._quote_params(sym, ms)
df = T.load_cached("option-quote", sym, p, a, z, cache=mk.THETA_EXTRA, lazy=True).filter(pl.col("minute") <= ms[-1]).select(
    "date", "minute", "expiration", "strike", "right", "bid", "ask").collect()
b = pl.when(pl.col("minute") <= ms[0]).then(0).otherwise(1).cast(pl.Int64)
df = df.with_columns(b.alias("b")).rechunk()
print(df.height, "strike distinct", df["strike"].n_unique(), "strike*1000 exact:", ((df["strike"] * 1000).round() / 1000 == df["strike"]).all())
keys = ["date", "expiration", "strike", "right", "b"]
packed = ((pl.col("date").to_physical().cast(pl.Int64) * 64 + (pl.col("expiration") - pl.col("date")).dt.total_days()) * 2
          + (pl.col("right") == "P").cast(pl.Int64)) * 8 + pl.col("b")
packed = packed * 100_000_000 + (pl.col("strike") * 1000).round().cast(pl.Int64)
dk = df.with_columns(packed.alias("k"))
print("packed injective:", dk.select(pl.struct(keys).n_unique()).item() == dk["k"].n_unique())


def t(label, fn, n=4):
    bw = bc = 1e9
    for _ in range(n):
        w, c = time.perf_counter(), time.process_time()
        out = fn()
        bw, bc = min(bw, time.perf_counter() - w), min(bc, time.process_time() - c)
    print(f"{label:30s} wall {bw:.3f}s cpu {bc:.2f}s rows {out.height}")


for eng in ("streaming", "in-memory"):
    t(f"5 keys {eng}", lambda: df.lazy().group_by(*keys).agg(pl.col("bid", "ask").max_by("minute")).collect(engine=eng))
    t(f"packed key {eng}", lambda: dk.lazy().group_by("k").agg(pl.col("bid", "ask").max_by("minute")).collect(engine=eng))
    t(f"packed + compute {eng}", lambda: df.lazy().with_columns(packed.alias("k")).group_by("k").agg(pl.col("bid", "ask").max_by("minute")).collect(engine=eng))
