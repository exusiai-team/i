"""两份 Result.save 目录的三张表逐表 equals。用法：python -B same.py <目录 A> <目录 B>"""
import sys
from pathlib import Path

import polars as pl

a, b = Path(sys.argv[1]), Path(sys.argv[2])
ok = True
for t in ("equity", "trades", "events"):
    x, y = pl.read_parquet(a / f"{t}.parquet"), pl.read_parquet(b / f"{t}.parquet")
    same = x.equals(y)
    ok &= same
    print(t, x.shape, "same" if same else "DIFF")
sys.exit(0 if ok else 1)
