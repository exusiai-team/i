"""bitcheck.data_fingerprint：现行 (路径, 大小, mtime) 对 按内容（thetadl.fingerprint）的耗时。用法：python -B bench_datafp.py"""
import os
import sys
import time
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl  # noqa: E402
from scripts import bitcheck as B  # noqa: E402

t = time.perf_counter()
B.data_fingerprint(IB2 / "data")
print(f"mtime version {time.perf_counter() - t:.2f}s", flush=True)
files = []
stack = [Path(os.path.realpath(IB2 / "data"))]
while stack:
    with os.scandir(stack.pop()) as it:
        for e in it:
            (stack.append(Path(e.path)) if e.is_dir(follow_symlinks=True) else files.append(Path(e.path)))
print(f"{len(files)} files, {sum(f.stat().st_size for f in files) / 1e9:.1f} GB", flush=True)
big = [f for f in files if not f.name.endswith(".parquet") and f.stat().st_size > 1e6]
print(f"non-parquet > 1 MB: {len(big)} ({sum(f.stat().st_size for f in big) / 1e9:.2f} GB)", flush=True)
t = time.perf_counter()
for f in files:
    thetadl.fingerprint(f)
print(f"content version (cold-ish) {time.perf_counter() - t:.2f}s", flush=True)
thetadl._FINGERPRINTS.clear()
t = time.perf_counter()
for f in files:
    thetadl.fingerprint(f)
print(f"content version (2nd, OS cache warm) {time.perf_counter() - t:.2f}s", flush=True)
