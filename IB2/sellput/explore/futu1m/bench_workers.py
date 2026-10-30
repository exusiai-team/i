"""#futu 1m：持续吞吐对并发数（QQQ、SOXL 2023-01 → 2026-09，90 个标的月；各组写到各自的临时根目录，共用一个限流器）。"""
import logging
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import futudata as fd  # noqa: E402
from futu import OpenQuoteContext  # noqa: E402

logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(message)s')
HERE = Path(__file__).parent
lim = fd.RateLimiter(*fd.RATE)
q = OpenQuoteContext(host='127.0.0.1', port=11111)
for w in map(int, sys.argv[1:]):
    root = HERE / f'root_w{w}'
    shutil.rmtree(root, ignore_errors=True)
    jobs = fd.todo(['QQQ', 'SOXL'], (2023, 1), (2026, 9), root)
    t = time.perf_counter()
    st = fd.download(q, jobs, workers=w, limiter=lim, root=root)
    dt = time.perf_counter() - t
    print(f'workers {w}: {len(jobs)} 个标的月 {st["rows"]} 行 {dt:.1f}s，每个 {dt / len(jobs):.2f}s，{st}', flush=True)
q.close()
