"""冷 / 热缓存下 `python -m scripts run <变体>` 的 pyinstrument 剖析（#114 续：冷读三个痛点）。
用法（在 IB2/ 下）：python -B sellput/explore/coldread/profile_cold.py QQQW <缓存目录> [--inproc] [--out 前缀]
  <缓存目录> 代替 scripts/_cache（空目录 = 冷启动）；--inproc 让分钟快照在本进程建（剖析看得到子进程里的调用）。"""
import argparse
import sys
import threading
import time
from pathlib import Path

import psutil

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))


class _Inline:
    """ProcessPoolExecutor 的替身：本进程顺序执行（只为剖析）。"""

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, fn, *its):
        return map(fn, *its)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("cache", type=Path)
    ap.add_argument("--inproc", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--noprof", action="store_true", help="不剖析，只计时")
    a = ap.parse_args()

    from pyinstrument import Profiler
    import concurrent.futures as cf
    from scripts.engine import market as mk
    from scripts.engine.backtest import backtest
    from scripts.plugin import registry
    from scripts import spec
    import scripts.__main__ as cli

    mk.CACHE = a.cache.resolve()
    if a.inproc:
        cf.ProcessPoolExecutor = _Inline

    peak = [0]
    stop = threading.Event()
    proc = psutil.Process()

    def watch():
        while not stop.is_set():
            peak[0] = max(peak[0], proc.memory_info().rss)
            time.sleep(0.02)

    threading.Thread(target=watch, daemon=True).start()
    prof = Profiler(interval=0.001)
    if not a.noprof:
        prof.start()
    t0 = time.perf_counter()
    st = registry.get(a.name)
    m = cli.load_market([st])
    t1 = time.perf_counter()
    res = backtest(st, m, spec.CAPITAL, "FULL")
    t2 = time.perf_counter()
    if not a.noprof:
        prof.stop()
    stop.set()
    print(f"load_market {t1 - t0:.2f}s  backtest {t2 - t1:.2f}s  total {t2 - t0:.2f}s  peak {peak[0] / 1e9:.2f} GB  trades {res.trades.height}")
    if a.out:
        res.save(Path(a.out).with_suffix(".res"))
    if a.out and not a.noprof:
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.with_suffix(".txt").write_text(prof.output_text(unicode=True, color=False, show_all=False), encoding="utf-8")
        from pyinstrument.renderers import JSONRenderer
        out.with_suffix(".json").write_text(prof.output(JSONRenderer()), encoding="utf-8")


if __name__ == "__main__":
    main()
