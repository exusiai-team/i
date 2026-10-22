"""一单配腿：现行（建当天缓存再按腿读） vs 直接对原始月文件按腿读（不建当天缓存）。逐值比较两者输出。
用法：python -B bench_legs.py QQQ 2024-03-15"""
import sys
import tempfile
import time
from datetime import date, time as dtime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl  # noqa: E402
from scripts.engine import market as mk  # noqa: E402
from scripts.engine.contract import OptionContract  # noqa: E402

sym, day = sys.argv[1], date.fromisoformat(sys.argv[2])
win = (dtime(15, 50), dtime(16, 0))
p = mk._raw_params(sym, win)
# 取当天 15:50 链上到期最近的两个 put 当腿
snap = (thetadl.load_cached("option-quote", sym, p, day, day, cache=mk.THETA_EXTRA, lazy=True)
        .filter((pl.col("minute") == dtime(15, 50)) & (pl.col("right") == "P")).collect())
e = snap["expiration"].min()
ks = snap.filter(pl.col("expiration") == e)["strike"].sort().to_list()
legs = [OptionContract(sym, e, ks[len(ks) // 2], "P"), OptionContract(sym, e, ks[len(ks) // 2 - 3], "P")]
print(legs)


def t(label, fn, n=5):
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - t0)
    print(f"{label:50s} {best * 1e3:7.1f} ms")
    return out


def current():
    with tempfile.TemporaryDirectory() as d, mock.patch.object(mk, "CACHE", Path(d)):
        return mk._leg_rows(mk._raw_minutes(sym, day, win), legs)


raw = lambda: thetadl.load_cached("option-quote", sym, p, day, day, cache=mk.THETA_EXTRA, lazy=True)
a = t("current: build day cache + read legs", current, n=3)
b = t("direct: load_cached + _leg_rows", lambda: mk._leg_rows(raw(), legs))
print(mk._leg_rows.__doc__ is not None)
print("plan:\n", raw().filter(pl.col("expiration").is_in([e]) & pl.col("strike").is_in([c.strike for c in legs])).explain()[:1500])
order = np.lexsort((a[0], a[1]))
order_b = np.lexsort((b[0], b[1]))
print("same rows:", all(np.array_equal(x[order], y[order_b]) for x, y in zip(a, b)), len(a[0]), len(b[0]))
for i, (x, y) in enumerate(zip(a, b)):
    xs, ys = x[order], y[order_b]
    print(i, x.dtype, y.dtype, np.array_equal(xs, ys, equal_nan=True), xs[:3], ys[:3])
