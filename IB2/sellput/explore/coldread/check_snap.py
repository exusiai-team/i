"""分钟快照 v3（一个时刻一个文件、内容哈希）对 v2（按整组时刻）逐值核对，并量全量冷建的墙钟与子进程内存峰值。
v2 的各组时刻从 scripts/_cache/minute 的旧文件名推出；按 load_market 的做法汇总成一个进程池建。
用法：python -B check_snap.py <缓存目录> [每个子进程的月数] [--sym SPY] [--no-check]"""
import sys
import threading
import time
from collections import defaultdict
from datetime import time as dtime
from pathlib import Path

import polars as pl
import psutil

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from scripts import spec  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

OLD = IB2 / "scripts" / "_cache" / "minute"


def tags():
    out = defaultdict(set)
    for f in OLD.glob("*_v2_*.parquet"):
        sym, tag = f.name.split("_")[:2]
        out[sym].add(tuple(dtime(int(t[:2]), int(t[2:])) for t in tag.split("-")))
    return out


def peak_watch(stop, box):
    me = psutil.Process()
    while not stop.is_set():
        try:
            box[0] = max(box[0], sum(c.memory_info().rss for c in me.children(recursive=True)))
        except psutil.Error:
            pass
        time.sleep(0.05)


def main():
    cache = Path(sys.argv[1]).resolve()
    if len(sys.argv) > 2 and sys.argv[2].isdigit():
        mk.SNAP_MONTHS_PER_PROC = int(sys.argv[2])
    only = sys.argv[sys.argv.index("--sym") + 1] if "--sym" in sys.argv else None
    mk.CACHE = cache
    a, b = spec.WINDOWS["FULL"]
    want = {s: t for s, t in tags().items() if only in (None, s)}
    t0 = time.perf_counter()
    plans = {(s, ms): mk._snapshot_plan(s, ms, a, b) for s, ts in want.items() for ms in sorted(ts)}
    todo = [t for _, td in plans.values() for t in td]
    t1 = time.perf_counter()
    stop, box = threading.Event(), [0]
    th = threading.Thread(target=peak_watch, args=(stop, box), daemon=True)
    th.start()
    mk._build_snapshots(todo)
    stop.set()
    th.join()
    t2 = time.perf_counter()
    months = len({(t[0], t[3]) for t in todo})
    print(f"plan {t1 - t0:.2f}s build {t2 - t1:.2f}s ({len(todo)} todo, {months} sym-months, "
          f"{mk.SNAP_MONTHS_PER_PROC}/proc) child peak RSS {box[0] / 1e9:.2f} GB", flush=True)
    t3 = time.perf_counter()
    for (s, ms), (files, _) in plans.items():
        mk._read_snapshots(files, a, b)
    print(f"warm read all plans {time.perf_counter() - t3:.2f}s", flush=True)
    if "--no-check" in sys.argv:
        return
    bad = n = 0
    for (s, ms), (files, _) in plans.items():
        tag = "-".join(f"{m:%H%M}" for m in sorted(ms))
        for f in files:
            m, ym = f.name.split("_")[1], f.name.split("_")[3]
            old = OLD / f"{s}_{tag}_v2_{ym}.parquet"
            if not old.exists():
                continue
            x = pl.read_parquet(old).filter(pl.col("minute") == dtime(int(m[:2]), int(m[2:])))
            y = pl.read_parquet(f)
            n += 1
            if not x.equals(y):
                bad += 1
                print(f"DIFF {s} {tag} {f.name}: {x.shape} vs {y.shape}")
        old_n = len(list(OLD.glob(f"{s}_{tag}_v2_*.parquet")))
        new_n = len({f.name.split("_")[3] for f in files})
        if old_n != new_n:
            print(f"MONTHS {s} {tag}: v2 {old_n} vs v3 {new_n}")
        # 读出的整表：每条 (日, 时刻) 链与 v2 相同（行序不同处只在链之间）
        have = {f.stem.rsplit("_v2_", 1)[1] for f in OLD.glob(f"{s}_{tag}_v2_*.parquet")}
        files = [f for f in files if f.name.split("_")[3] in have]          # 只比 v2 也有的月
        got = mk.Market({}, {}, {s: mk._read_snapshots(files, a, b)}, minute_raw=lambda *x: None)._snap[s]
        ref = mk.Market({}, {}, {s: pl.scan_parquet(sorted(OLD.glob(f"{s}_{tag}_v2_*.parquet")))
                                 .filter((pl.col("date") >= a) & (pl.col("date") <= b))
                                 .with_columns(pl.col("right").cast(mk.RIGHT)).collect()}, minute_raw=lambda *x: None)._snap[s]
        if got.at.keys() != ref.at.keys() or any(not got.get(k).equals(ref.get(k)) for k in ref.at):
            bad += 1
            print(f"CHAINS DIFF {s} {tag}")
    print(f"checked {n} minute-month files + chains: {bad} differ")


if __name__ == "__main__":
    main()
