"""thetadl._sources 单次调用剖析：一天的盘中报价任务、一个月的 EOD 任务各调 N 次。用法：python -B bench_sources.py QQQ 2024-03-15"""
import sys
import time
from datetime import date
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
import thetadl  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

sym, day = sys.argv[1], date.fromisoformat(sys.argv[2])
p = mk._raw_params(sym, ())
jobs = {"quote day": thetadl.Job("option-quote", sym, day, day, mk.THETA_EXTRA / sym / "_read.parquet", p),
        "eod month": thetadl.Job("option-eod", sym, day.replace(day=1), mk._month_end(day), thetadl.CACHE / sym / "_read.parquet", {"max_dte": 50})}
for label, job in jobs.items():
    folders = [job.path.parent] + ([thetadl.THETA_EXTRA / job.sym] if job.path.parent.parent == thetadl.CACHE else [])
    n_entries = sum(len(list(f.iterdir())) for f in folders if f.is_dir())
    thetadl._sources(job)
    t0 = time.perf_counter()
    for _ in range(50):
        out = thetadl._sources(job)
    dt = (time.perf_counter() - t0) / 50
    print(f"{label}: {dt * 1e3:.2f} ms/call, {len(out)} sources, {n_entries} entries in old-path folders {folders}")

from pyinstrument import Profiler  # noqa: E402
prof = Profiler(interval=0.0002)
prof.start()
for _ in range(200):
    thetadl._sources(jobs["quote day"])
prof.stop()
print(prof.output_text(unicode=True, color=False, show_all=True)[:4000])
