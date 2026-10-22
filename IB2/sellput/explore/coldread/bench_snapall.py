"""一个标的全段分钟快照冷建：子进程（现行）vs 本进程，墙钟与 CPU。用法：python -B bench_snapall.py IWM 13:30,15:50 <空缓存目录> [--inproc]"""
import concurrent.futures as cf
import sys
import time
from datetime import time as dtime
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from scripts import spec  # noqa: E402
from scripts.engine import market as mk  # noqa: E402


class _Inline:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, fn, *its):
        out = []
        for args in zip(*its):
            t = time.perf_counter()
            out.append(fn(*args))
            print(f"  {args[3]:%Y-%m} {time.perf_counter() - t:.3f}s", flush=True)
        return out


def main():
    sym, mins, cache = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    ms = tuple(dtime(*map(int, s.split(":"))) for s in mins.split(","))
    mk.CACHE = cache.resolve()
    if "--inproc" in sys.argv:
        cf.ProcessPoolExecutor = _Inline
    a, b = spec.WINDOWS["FULL"]
    w, c = time.perf_counter(), time.process_time()
    df = mk._minute_snapshots(sym, ms, a, b)
    print(f"{sym} {'inproc' if '--inproc' in sys.argv else 'subproc'} wall {time.perf_counter() - w:.2f}s main-cpu {time.process_time() - c:.2f}s rows {df.height}")


if __name__ == "__main__":
    main()
