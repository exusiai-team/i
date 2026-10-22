"""某标的 1 分钟报价原始文件的规模：文件数、大小、行数、行组数、footer 大小。用法：python -B rawinfo.py QQQ"""
import struct
import sys
import time
from pathlib import Path

import pyarrow.parquet as pq

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from scripts.engine import market as mk  # noqa: E402

sym = sys.argv[1]
paths = mk._quote_paths(mk.THETA_EXTRA, sym)
tot = rows = rgs = 0
foot = []
for name, p in paths.items():
    md = pq.ParquetFile(p).metadata
    tot += p.stat().st_size
    rows += md.num_rows
    rgs += md.num_row_groups
    with open(p, "rb") as f:
        f.seek(-8, 2)
        n = struct.unpack("<I", f.read(4))[0]
    foot.append(n)
print(f"{sym}: {len(paths)} files {tot / 1e9:.2f} GB {rows / 1e6:.1f} M rows {rgs} row groups; footer bytes median {sorted(foot)[len(foot) // 2]} max {max(foot)}")
for name in list(paths)[:3] + list(paths)[-3:]:
    md = pq.ParquetFile(paths[name]).metadata
    print(name, paths[name].stat().st_size, md.num_rows, md.num_row_groups, md.created_by)
# footer 读取耗时（open + seek + read footer）
t = time.perf_counter()
for p in paths.values():
    with open(p, "rb") as f:
        f.seek(-8, 2)
        n = struct.unpack("<I", f.read(4))[0]
        f.seek(-8 - n, 2)
        f.read(n)
dt = time.perf_counter() - t
print(f"footer read {len(paths)} files {dt * 1e3:.1f} ms ({dt / len(paths) * 1e6:.0f} us/file)")
t = time.perf_counter()
for p in paths.values():
    p.stat()
dt = time.perf_counter() - t
print(f"stat {len(paths)} files {dt * 1e3:.1f} ms ({dt / len(paths) * 1e6:.0f} us/file)")
