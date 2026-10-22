"""步骤 2 全量跑之前：挑最大的几对试跑 hive.check，量耗时与峰值内存（psutil RSS）。"""
import sys
import threading
import time
from pathlib import Path

import polars as pl
import psutil

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive as H
from paths import EXTRA

drop = pl.read_parquet(Path(__file__).with_name('drop.parquet'))
pick = [drop.filter(pl.col('src').str.contains(pat)).row(0, named=True) for pat in sys.argv[1:]]
proc, peak = psutil.Process(), [0]


def watch():
    while True:
        peak[0] = max(peak[0], proc.memory_info().rss)
        time.sleep(0.05)


threading.Thread(target=watch, daemon=True).start()
for r in pick:
    t, peak[0] = time.perf_counter(), 0
    res = H.check(EXTRA.resolve(), r)
    print(res, f'{time.perf_counter() - t:.1f}s', f'peak {peak[0] / 1e9:.2f} GB', flush=True)
