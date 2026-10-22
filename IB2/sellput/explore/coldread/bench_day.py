"""minute_path 每天缓存冷建的分段耗时。用法：python -B bench_day.py QQQ 2024-03-15 [15:50-16:00]"""
import os
import sys
import tempfile
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

sym, day = sys.argv[1], date.fromisoformat(sys.argv[2])
win = tuple(dtime(*map(int, s.split(":"))) for s in (sys.argv[3] if len(sys.argv) > 3 else "15:50-16:00").split("-"))
p = mk._raw_params(sym, win)
raws = mk._raw_files(sym, day, p)
print(sym, day, p, [r.name for r in raws])
tmp = Path(tempfile.mkdtemp())


def t(label, fn, n=5):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - t0)
    print(f"{label:50s} {best * 1e3:7.1f} ms  {getattr(out, 'height', out)}")
    return out


raw = lambda: thetadl.load_cached("option-quote", sym, p, day, day, cache=mk.THETA_EXTRA, lazy=True).filter(pl.col("date") == day)
t("_sources", lambda: len(thetadl._sources(thetadl.Job("option-quote", sym, day, day, mk.THETA_EXTRA / sym / "_read.parquet", p))))
t("load_cached (plan only)", lambda: raw() is not None)
t("collect view (in-memory)", lambda: raw().select(mk._PATH_COLS).collect(engine="in-memory"))
t("collect view (streaming)", lambda: raw().select(mk._PATH_COLS).collect(engine="streaming"))
df = t("collect view + sort", lambda: raw().select(mk._PATH_COLS).sort(mk._PATH_ORDER).collect())
f = tmp / "a.parquet"
t("sink_parquet (current)", lambda: raw().select(mk._PATH_COLS).sort(mk._PATH_ORDER).sink_parquet(f, row_group_size=mk.PATH_ROW_GROUP) or f.stat().st_size)
t("write_parquet df zstd rg4096", lambda: df.write_parquet(f, row_group_size=mk.PATH_ROW_GROUP) or f.stat().st_size)
t("write_parquet df lz4 rg4096", lambda: df.write_parquet(f, compression="lz4", row_group_size=mk.PATH_ROW_GROUP) or f.stat().st_size)
t("write_parquet df zstd rg 64k", lambda: df.write_parquet(f, row_group_size=65536) or f.stat().st_size)
w = df.filter(pl.col("minute").is_between(*win))
print("rows in window", w.height, "of", df.height)
t("raw decode day cols only", lambda: pl.scan_parquet(raws).filter(thetadl._day_between("option-quote", day, day, thetadl._schema(raws[0])))
  .select("timestamp", "expiration", "strike", "right", "bid", "ask").collect())
t("raw decode day timestamp only", lambda: pl.scan_parquet(raws).filter(thetadl._day_between("option-quote", day, day, thetadl._schema(raws[0])))
  .select("timestamp").collect())
