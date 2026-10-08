"""Step 4a：细 k 网格（README 基准、slip 0.5、$25k/$100k/$1M），用于同回撤比较。缓存 out/fine.csv。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

CONDS = [("readme", 0.5, c) for c in (25_000, 100_000, 1_000_000)]


def main():
    import polars as pl
    from lib import S
    caps = {t: {int(k): tuple(v) for k, v in c.items()} for t, c in json.loads((OUT / "caps.json").read_text()).items()}
    r = lambda a, b, s: [round(a + s * i, 3) for i in range(int(round((b - a) / s)) + 1)]  # noqa: E731
    jobs = []
    for t in ("A", "C"):
        for c in CONDS:
            for k in r(0.5, 1.6, 0.01):
                jobs.append((f"{t}3", t, k, False, caps[t], 1.0, c))
                jobs.append((f"{t}4", t, k, True, caps[t], 1.0, c))
            for k in r(0.5, 1.8, 0.01):
                jobs.append((f"{t}u", t, k, False, None, 1.0, c))
    for c in CONDS:
        for k in r(0.30, 1.0, 0.01):
            jobs.append(("B4s", "B4", k, False, S.TAIL_CAP["B4"], k, c))
            jobs.append(("B4k", "B4", k, False, S.TAIL_CAP["B4"], 1.0, c))
    print(len(jobs), "jobs", flush=True)
    with Pool(7) as pool:
        pts = pool.map(point, jobs, chunksize=4)
    pl.DataFrame(pts).write_csv(OUT / "fine.csv")


if __name__ == "__main__":
    main()
