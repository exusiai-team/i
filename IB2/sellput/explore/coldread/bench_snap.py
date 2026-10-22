"""分钟快照建一个月的分段耗时：只解码原始列 / 研究视图 / 视图 + as-of 全量。用法：python -B bench_snap.py SPY 2026-04 13:30,15:50"""
import sys
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

sym, ym, mins = sys.argv[1], sys.argv[2], sys.argv[3]
y, m = map(int, ym.split("-"))
a = date(y, m, 1)
z = mk._month_end(a)
minutes = tuple(dtime(*map(int, s.split(":"))) for s in mins.split(","))
p = mk._quote_params(sym, minutes)
head = f"{sym}_quote_1m_{p['start']}-{p['end']}_dte{p['max_dte']}_{a:%Y%m}"
raws = [f for x, f in mk._quote_paths(mk.THETA_EXTRA, sym).items() if x.startswith(head)]
print(sym, ym, p, [r.name for r in raws])


def t(label, fn, n=3):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - t0)
    h = out.height if hasattr(out, "height") else out
    print(f"{label:40s} {best:6.3f}s  rows {h}")
    return out


t("raw cols only (6 cols)", lambda: pl.scan_parquet(raws).select("timestamp", "expiration", "strike", "right", "bid", "ask").collect(engine="streaming"))
t("raw timestamp only", lambda: pl.scan_parquet(raws).select("timestamp").collect(engine="streaming"))
t("_sources", lambda: len(thetadl._sources(thetadl.Job("option-quote", sym, a, z, mk.THETA_EXTRA / sym / "_read.parquet", p))), n=5)
view = lambda: thetadl.load_cached("option-quote", sym, p, a, z, cache=mk.THETA_EXTRA, lazy=True).filter(pl.col("minute") <= max(minutes))
t("view (load_cached lazy) collect", lambda: view().collect(engine="streaming"))
t("view + asof (streaming)", lambda: mk.asof_snapshot_lazy(view(), minutes).collect(engine="streaming"))
