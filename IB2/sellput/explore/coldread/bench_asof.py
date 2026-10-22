"""分钟快照一个月：各段的墙钟 / CPU 时间，与 as-of 分组键的几种写法。用法：python -B bench_asof.py SPY 2026-04 13:30,15:50"""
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
ms = tuple(dtime(*map(int, s.split(":"))) for s in mins.split(","))
p = mk._quote_params(sym, ms)
view = lambda: thetadl.load_cached("option-quote", sym, p, a, z, cache=mk.THETA_EXTRA, lazy=True).filter(pl.col("minute") <= max(ms))


def t(label, q, n=4):
    bw = bc = 1e9
    for _ in range(n):
        w, c = time.perf_counter(), time.process_time()
        out = q().collect(engine="streaming")
        bw, bc = min(bw, time.perf_counter() - w), min(bc, time.process_time() - c)
    print(f"{label:40s} wall {bw:.3f}s cpu {bc:.2f}s rows {out.height}")
    return out


def asof_enum(raw, minutes):
    """同 asof_snapshot_lazy，分组前把 right 转成 Enum（UInt8），出表前转回 String。"""
    s = sorted(minutes)
    keys = ["date", "expiration", "strike", "right"]
    b = pl.when(pl.col("minute") <= s[0]).then(0)
    for j, mm in enumerate(s[1:], 1):
        b = b.when(pl.col("minute") <= mm).then(j)
    ok = (raw.filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid")) & (pl.col("minute") <= s[-1]))
          .with_columns(b.cast(pl.Int64).alias("b"), pl.col("right").cast(mk.RIGHT)))
    last = ok.group_by(*keys, "b").agg(pl.col("bid", "ask").max_by("minute"))
    return (last.sort(*keys, "b")
            .with_columns(pl.col("b").shift(-1, fill_value=len(s)).over(keys).alias("nb"))
            .with_columns(pl.int_ranges("b", "nb").alias("j")).explode("j", empty_as_null=False)
            .with_columns(pl.col("j").replace_strict(list(range(len(s))), s, return_dtype=pl.Time).alias("minute"),
                          pl.col("right").cast(pl.String))
            .select("date", "minute", *mk._CHAIN_COLS).sort(mk._SNAP_ORDER))


raws = mk._raw_files(sym, a, p)
t("decode 6 raw cols", lambda: pl.scan_parquet(raws).select("timestamp", "expiration", "strike", "right", "bid", "ask"))
t("view", view)
t("view + valid filter", lambda: view().filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid"))))
x = t("asof (current)", lambda: mk.asof_snapshot_lazy(view(), ms))
y_ = t("asof (right Enum)", lambda: asof_enum(view(), ms))
print("same:", x.equals(y_))
