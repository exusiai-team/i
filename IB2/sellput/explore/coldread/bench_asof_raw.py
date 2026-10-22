"""分钟快照原型：在原始列上分组（到期、方向保持原始字符串，钟点用 _clock 的整数写法），分组后再转研究列、套口径。
与现行 asof_snapshot_lazy(load_cached(...)) 逐值比较、比耗时。用法：python -B bench_asof_raw.py SPY 2026-04 13:30,15:50"""
import sys
import time
from datetime import date, datetime, time as dtime
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl as T  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

sym, ym, mins = sys.argv[1], sys.argv[2], sys.argv[3]
y, m = map(int, ym.split("-"))
a = date(y, m, 1)
z = mk._month_end(a)
ms = tuple(sorted(dtime(*map(int, s.split(":"))) for s in mins.split(",")))
p = mk._quote_params(sym, ms)
job = T.Job("option-quote", sym, a, z, mk.THETA_EXTRA / sym / "_read.parquet", p)


def used():
    sources = T._sources(job)
    out, cursor = [], job.a
    for s_a, s_b, _ in sorted(sources, key=lambda s: s[:2]):
        if s_b < cursor or s_a > job.b:
            continue
        through, seg = T._cover(sources, max(cursor, s_a), min(job.b, s_b))
        out.extend(seg)
        cursor = through + __import__("datetime").timedelta(days=1)
    return [u for u in out if u[2] is not None]


def current():
    raw = T.load_cached("option-quote", sym, p, a, z, cache=mk.THETA_EXTRA, lazy=True).filter(pl.col("minute") <= ms[-1])
    return mk.asof_snapshot_lazy(raw, ms)


def proto():
    keys = ["date", "expiration", "strike", "right"]
    lo_t, hi_t = (datetime.strptime(p[k], "%H%M").time() for k in ("start", "end"))
    frames = []
    for lo, hi, path in used():
        schema = T._schema(path)
        ny = T._clock(schema, lo, hi)
        frames.append(pl.scan_parquet(path).filter(T._day_between("option-quote", lo, hi, schema))
                      .select(ny.dt.date().alias("date"), ny.dt.time().alias("minute"), "expiration", "strike", "right", "bid", "ask"))
    raw = pl.concat(frames)
    b = pl.when(pl.col("minute") <= ms[0]).then(0)
    for j, mm in enumerate(ms[1:], 1):
        b = b.when(pl.col("minute") <= mm).then(j)
    ok = (raw.filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid"))
                     & (pl.col("minute") <= ms[-1]) & pl.col("minute").is_between(lo_t, hi_t))
          .with_columns(b.cast(pl.Int64).alias("b")))
    last = (ok.group_by(*keys, "b").agg(pl.col("bid", "ask").max_by("minute"))
            .with_columns(T._exp(), pl.col("right").str.slice(0, 1)))
    cond = T._scope(job, pl.col("date"), pl.col("expiration"), pl.col("right"), pl.lit(lo_t))   # 时间窗已在分组前过滤
    last = last.filter(pl.all_horizontal(cond))
    s = ms
    return (last.sort(*keys, "b")
            .with_columns(pl.col("b").shift(-1, fill_value=len(s)).over(keys).alias("nb"))
            .with_columns(pl.int_ranges("b", "nb").alias("j")).explode("j", empty_as_null=False)
            .with_columns(pl.col("j").replace_strict(list(range(len(s))), s, return_dtype=pl.Time).alias("minute"))
            .select("date", "minute", *mk._CHAIN_COLS).sort(mk._SNAP_ORDER)
            .cast({"strike": pl.Float64, "bid": pl.Float64, "ask": pl.Float64}))


def t(label, q, n=4):
    bw = bc = 1e9
    for _ in range(n):
        w, c = time.perf_counter(), time.process_time()
        out = q().collect(engine="streaming")
        bw, bc = min(bw, time.perf_counter() - w), min(bc, time.process_time() - c)
    print(f"{label:30s} wall {bw:.3f}s cpu {bc:.2f}s rows {out.height}")
    return out


x = t("current", current)
y_ = t("proto (group raw cols)", proto)
print("same:", x.equals(y_), x.schema == y_.schema)
