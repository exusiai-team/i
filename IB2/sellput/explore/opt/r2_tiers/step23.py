"""Step 2：各家族网格，分块缓存到 out/grid_<group>.csv。用法：python step23.py A|C|B4"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

KG = [round(1.0 + 0.04 * i, 2) for i in range(16)]
UNI = [round(0.5 + 0.02 * i, 2) for i in range(66)]
KB = [round(0.40 + 0.05 * i, 2) for i in range(13)]


def main(group):
    import polars as pl
    from lib import S
    caps = {t: {int(k): tuple(v) for k, v in c.items()} for t, c in json.loads((OUT / "caps.json").read_text()).items()}
    jobs = []
    if group in ("A", "C"):
        t = group
        for k in KG:
            for c in COND12:
                jobs.append((f"{t}3", t, k, False, caps[t], 1.0, c))
                jobs.append((f"{t}4", t, k, True, caps[t], 1.0, c))
        for k in UNI:
            for c in COND12:
                jobs.append((f"{t}u", t, k, False, None, 1.0, c))
    else:
        for k in KB:
            for c in COND12:
                jobs.append(("B4s", "B4", k, False, S.TAIL_CAP["B4"], k, c))
                jobs.append(("B4k", "B4", k, False, S.TAIL_CAP["B4"], 1.0, c))
    print(group, len(jobs), "jobs", flush=True)
    with Pool(7) as pool:
        pts = pool.map(point, jobs, chunksize=4)
    pl.DataFrame(pts).write_csv(OUT / f"grid_{group}.csv")


if __name__ == "__main__":
    main(sys.argv[1])
