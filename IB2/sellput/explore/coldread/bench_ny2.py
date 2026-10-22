"""美东墙钟整数换算的几种写法：耗时与逐值核对。用法：python -B bench_ny2.py <原始 parquet>"""
import sys
import time
from datetime import datetime

import polars as pl

TZ = "America/New_York"
h = pl.datetime_range(datetime(1970, 1, 1), datetime(2100, 1, 1), "1h", time_unit="ms", time_zone="UTC", eager=True)
off = h.dt.convert_time_zone(TZ).dt.replace_time_zone(None).dt.epoch("ms") - h.dt.epoch("ms")
chg = (off != off.shift(1)).fill_null(False)
bounds, offs = h.dt.epoch("ms").filter(chg), off.filter(chg)
# 每年恰好两次切换：夏令时起（偏移 -4h）、止（-5h）
years = h.filter(chg).dt.year()
assert (years.value_counts()["count"] == 2).all()
st = bounds.filter(offs == -4 * 3600_000)
en = bounds.filter(offs == -5 * 3600_000)
yrs = years.filter(offs == -4 * 3600_000)
assert (yrs.to_list() == years.filter(offs == -5 * 3600_000).to_list())
Y0 = yrs[0]
print("years", yrs[0], yrs[-1], len(yrs))

slow = pl.col("timestamp").dt.convert_time_zone(TZ).dt.replace_time_zone(None)


def by_year_gather():
    ms = pl.col("timestamp").dt.epoch("ms")
    i = ms.cast(pl.Datetime("ms")).dt.year().cast(pl.Int64) - Y0
    s, e = pl.lit(st).gather(i), pl.lit(en).gather(i)
    return (ms + pl.when((ms >= s) & (ms < e)).then(-4 * 3600_000).otherwise(-5 * 3600_000)).cast(pl.Datetime("ms"))


def by_year_replace():
    ms = pl.col("timestamp").dt.epoch("ms")
    y = ms.cast(pl.Datetime("ms")).dt.year()
    s = y.replace_strict(yrs.to_list(), st.to_list(), return_dtype=pl.Int64)
    e = y.replace_strict(yrs.to_list(), en.to_list(), return_dtype=pl.Int64)
    return (ms + pl.when((ms >= s) & (ms < e)).then(-4 * 3600_000).otherwise(-5 * 3600_000)).cast(pl.Datetime("ms"))


def window(a_ms, b_ms):
    """只用 [a, b) 内的切换（一个月的文件至多一次）：when 链。"""
    ms = pl.col("timestamp").dt.epoch("ms")
    k = [i for i, b in enumerate(bounds.to_list()) if a_ms <= b < b_ms]
    lo = max([i for i, b in enumerate(bounds.to_list()) if b < a_ms], default=None)
    o0 = offs[lo] if lo is not None else -5 * 3600_000
    e = pl.lit(o0)
    for i in reversed(k):
        e = pl.when(ms >= bounds[i]).then(offs[i]).otherwise(e) if False else e
    expr = pl.lit(o0, pl.Int64)
    for i in k:
        expr = pl.when(ms >= bounds[i]).then(pl.lit(offs[i], pl.Int64)).otherwise(expr)
    return (ms + expr).cast(pl.Datetime("ms"))


lf = pl.scan_parquet(sys.argv[1])
ts = lf.select(pl.col("timestamp").dt.epoch("ms").min().alias("a"), pl.col("timestamp").dt.epoch("ms").max().alias("b")).collect()
a_ms, b_ms = ts["a"][0], ts["b"][0] + 1


def t(label, e, n=5):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        out = lf.select(e.dt.date().alias("d"), e.dt.time().alias("t")).collect(engine="streaming")
        best = min(best, time.perf_counter() - t0)
    ok = lf.select((e == slow).all()).collect().item()
    print(f"{label:20s} {best:.3f}s  {'equal' if ok else 'DIFF'}")


t("slow", slow)
t("by_year_gather", by_year_gather())
t("by_year_replace", by_year_replace())
t("window", window(a_ms, b_ms))
t("epoch only", pl.col("timestamp").dt.epoch("ms").cast(pl.Datetime("ms")))
