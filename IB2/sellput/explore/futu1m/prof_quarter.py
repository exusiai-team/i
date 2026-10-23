"""#futu 1m：一个季度请求（QQQ 2025Q3）的本地开销拆分：fetch（含 SDK 在后台线程解析）、split_months、save（zstd 19）。
进程 CPU 包含 SDK 的后台线程；pyinstrument 只看主线程，所以两样都记。"""
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import psutil
from pyinstrument import Profiler

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import futudata as fd  # noqa: E402
from futu import OpenQuoteContext  # noqa: E402

HERE = Path(__file__).parent
proc = psutil.Process()
q = OpenQuoteContext(host='127.0.0.1', port=11111)


def cpu():
    c = proc.cpu_times()
    return c.user + c.system


lim = fd.RateLimiter(*fd.RATE)
p = Profiler(interval=0.0005)
p.start()
c0, t0 = cpu(), time.perf_counter()
df = fd.fetch(q, 'QQQ', date(2025, 7, 1), date(2025, 9, 30), lim)
c1, t1 = cpu(), time.perf_counter()
parts = fd.split_months(df)
c2, t2 = cpu(), time.perf_counter()
with tempfile.TemporaryDirectory() as d:
    for (y, m), v in parts.items():
        fd.save(v, fd.month_path('QQQ', y, m, Path(d)))
c3, t3 = cpu(), time.perf_counter()
p.stop()
q.close()
print(f'{df.height} 行：fetch 墙钟 {t1 - t0:.2f}s / CPU {c1 - c0:.2f}s；split {t2 - t1:.3f}s / {c2 - c1:.3f}s；'
      f'save {t3 - t2:.3f}s / {c3 - c2:.3f}s')
(HERE / 'prof_quarter.txt').write_text(p.output_text(unicode=True), encoding='utf-8')
