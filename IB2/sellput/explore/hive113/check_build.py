"""PLAN 步骤 1 的通过条件：hive 文件与旧路径同一文件、每个数据集 glob 可读、标的数与月份范围。"""
import os
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive as H
from paths import EXTRA

links, _ = H.plan(EXTRA.resolve(), (2026, 9))
bad = [r for r, s in links.items() if not os.path.samefile(EXTRA / r, s)]
extra = [p for ds in H.DATASETS for p in (EXTRA / ds).rglob('*') if p.is_file() and p.relative_to(EXTRA).as_posix() not in links]
print('links', len(links), 'not same file', len(bad), 'unexpected files', len(extra))
with pl.Config(tbl_rows=-1, tbl_width_chars=200):
    for ds in H.DATASETS:
        lf = H.scan(ds)
        keys = [k for k in ('underlying', 'at', 'year', 'month') if k in lf.collect_schema()]
        parts = lf.select(keys).unique().collect()            # 只读分区键：hive 键来自路径，polars 仍要逐文件读元数据
        ym = parts.select((pl.col('year').cast(pl.Int32) * 100 + (pl.col('month') if 'month' in keys else pl.lit(12)).cast(pl.Int32)).alias('ym'))
        print(ds, 'symbols', parts['underlying'].n_unique(), 'partitions', parts.height, 'from', ym['ym'].min(), 'to', ym['ym'].max())
