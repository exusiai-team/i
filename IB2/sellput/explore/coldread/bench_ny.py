"""美东墙钟的整数换算 vs convert_time_zone + replace_time_zone(None)：逐值核对（全部分钟 1990–2040 + 原始文件）与耗时。
用法：python -B bench_ny.py <原始 parquet>"""
import sys
import time
from datetime import datetime

import polars as pl

TZ = "America/New_York"


def tz_table(tz: str, a=1970, b=2100):
    """tz 在 [a, b) 年里的 (切换时刻 UTC 毫秒, 切换后的偏移毫秒)，以及第一段的偏移：按小时取样找偏移变化（美东都在整点切换）。"""
    h = pl.datetime_range(datetime(a, 1, 1), datetime(b, 1, 1), "1h", time_unit="ms", time_zone="UTC", eager=True)
    off = (h.dt.convert_time_zone(tz).dt.replace_time_zone(None).dt.epoch("ms") - h.dt.epoch("ms"))
    chg = (off != off.shift(1)).fill_null(False)
    return h.dt.epoch("ms").filter(chg), off.filter(chg), off[0]


t0 = time.perf_counter()
bounds, offs, first = tz_table(TZ)
print(f"table {time.perf_counter() - t0:.3f}s, {len(bounds)} transitions, first offset {first}")
B = pl.Series(bounds)
O = pl.Series([first, *offs.to_list()])


def ny_fast(col="timestamp"):
    ms = pl.col(col).dt.epoch("ms")
    return (ms + pl.lit(O).gather(pl.lit(B).search_sorted(ms, side="right"))).cast(pl.Datetime("ms"))


def ny_slow(col="timestamp"):
    return pl.col(col).dt.convert_time_zone(TZ).dt.replace_time_zone(None)


# 1. 全部分钟 1990–2040 逐值核对
m = pl.DataFrame({"timestamp": pl.datetime_range(datetime(1990, 1, 1), datetime(2040, 1, 1), "1m", time_unit="ms",
                                                 time_zone=TZ, eager=True)})
eq = m.select((ny_fast() == ny_slow()).all()).item()
print("all minutes 1990-2040:", m.height, "equal" if eq else "DIFF")
# 2. 原始文件
lf = pl.scan_parquet(sys.argv[1])
x = lf.select(ny_fast().alias("a"), ny_slow().alias("b")).collect()
print("raw file:", x.height, "equal" if x["a"].equals(x["b"]) else "DIFF", x.schema)


def t(label, e, n=5):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        lf.select(e.dt.date().alias("d"), e.dt.time().alias("t")).collect(engine="streaming")
        best = min(best, time.perf_counter() - t0)
    print(f"{label:20s} {best:.3f}s")


t("slow date+time", ny_slow())
t("fast date+time", ny_fast())
