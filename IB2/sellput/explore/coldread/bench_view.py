"""研究视图各部分的 CPU 时间（一个月原始文件、流式引擎）。用法：python -B bench_view.py <原始 parquet> <YYYY-MM>"""
import sys
import time
from datetime import date, time as dtime
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "download"))
import thetadl as T  # noqa: E402

f = Path(sys.argv[1])
y, m = map(int, sys.argv[2].split("-"))
a = date(y, m, 1)
z = (a.replace(day=28) + __import__("datetime").timedelta(days=4)).replace(day=1) - __import__("datetime").timedelta(days=1)
schema = T._schema(f)
ny = T._clock(schema, a, z)
lf = pl.scan_parquet(f).filter(T._day_between("option-quote", a, z, schema))


def t(label, *exprs, filt=None, n=4):
    bw = bc = 1e9
    for _ in range(n):
        q = lf.select(*exprs)
        if filt is not None:
            q = q.filter(filt)
        w, c = time.perf_counter(), time.process_time()
        q.collect(engine="streaming")
        bw, bc = min(bw, time.perf_counter() - w), min(bc, time.process_time() - c)
    print(f"{label:40s} wall {bw:.3f}s cpu {bc:.2f}s")


t("timestamp strike bid ask", "timestamp", "strike", "bid", "ask")
t("+ expiration right raw", "timestamp", "strike", "bid", "ask", "expiration", "right")
t("clock date+minute", ny.dt.date().alias("d"), ny.dt.time().alias("t"), "strike", "bid", "ask", "expiration", "right")
t("+ exp to_date", ny.dt.date().alias("d"), ny.dt.time().alias("t"), "strike", "bid", "ask", T._exp(), "right")
t("+ right slice", ny.dt.date().alias("date"), ny.dt.time().alias("minute"), "strike", "bid", "ask", T._exp(), pl.col("right").str.slice(0, 1))
v = lambda: T._slim_quote(lf, sort=False, ny=ny)
for label, q in [("full view no where", lambda: v()),
                 ("full view + where", lambda: T._slim_quote(lf, sort=False, ny=ny, where=T._scope(
                     T.Job("option-quote", "X", a, z, f, {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}),
                     pl.col("date"), pl.col("expiration"), pl.col("right"), pl.col("minute")))),
                 ("full view + where + cast", lambda: T.research_view(lf, "option-quote", sort=False, ny=ny, where=T._scope(
                     T.Job("option-quote", "X", a, z, f, {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}),
                     pl.col("date"), pl.col("expiration"), pl.col("right"), pl.col("minute"))))]:
    bw = bc = 1e9
    for _ in range(4):
        w, c = time.perf_counter(), time.process_time()
        q().select("date", "minute", "expiration", "strike", "right", "bid", "ask").collect(engine="streaming")
        bw, bc = min(bw, time.perf_counter() - w), min(bc, time.process_time() - c)
    print(f"{label:40s} wall {bw:.3f}s cpu {bc:.2f}s")
