"""#futu 1m：实跑 download/futudata.py（写到本目录的临时根），记墙钟、进程 CPU、峰值 RSS；
再逐月单独请求 SDK，与落盘文件逐值核对（DataFrame.equals）。

python -B run_dl.py <根目录名> <SYM,...> [<起始 YYYY-MM>] [--no-verify]
"""
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import futudata as fd  # noqa: E402
from futu import OpenQuoteContext  # noqa: E402

HERE = Path(__file__).parent
root, syms = HERE / sys.argv[1], sys.argv[2].split(',')
start = tuple(map(int, sys.argv[3].split('-'))) if len(sys.argv) > 3 and not sys.argv[3].startswith('--') else (2020, 1)
shutil.rmtree(root, ignore_errors=True)
peak = [0]
proc = psutil.Process()


def watch():
    while True:
        peak[0] = max(peak[0], proc.memory_info().rss)
        time.sleep(0.2)


threading.Thread(target=watch, daemon=True).start()
q = OpenQuoteContext(host='127.0.0.1', port=11111)
try:
    jobs = fd.todo(syms, start, (2026, 9), root)
    c0, t0 = proc.cpu_times(), time.perf_counter()
    st = fd.download(q, jobs, root=root)
    dt, c1 = time.perf_counter() - t0, proc.cpu_times()
    n = st['ok'] + st['nodata']
    print(f'下载：{len(jobs)} 次请求 {n} 个标的月 {st["rows"]} 行，墙钟 {dt:.1f}s（每个 {dt / n:.3f}s），'
          f'CPU {c1.user + c1.system - c0.user - c0.system:.1f}s，峰值 RSS {peak[0] / 1e9:.2f} GB，{st}', flush=True)
    if '--no-verify' not in sys.argv:
        lim = fd.RateLimiter(*fd.RATE)

        def same(j):
            s, y, m = j
            df = fd.fetch(q, s, *fd.month_bounds(y, m), lim)
            p = fd.month_path(s, y, m, root)
            return j, (df.equals(pl.read_parquet(p)) and df.schema == pl.read_parquet_schema(p)) if df.height \
                else p.with_suffix('.nodata').exists()

        months = [(s, y, m) for s in syms for y, m in fd.months(start, (2026, 9))]
        with ThreadPoolExecutor(12) as ex:
            res = list(ex.map(same, months))
        bad = [j for j, ok in res if not ok]
        print(f'核对：逐月单独请求 vs 落盘 {len(res)} 个标的月，不同 {len(bad)} 个 {bad[:10]}', flush=True)
finally:
    q.close()
