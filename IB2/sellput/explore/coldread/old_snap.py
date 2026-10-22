"""用改前的代码（bitcheck 导出的 base 树）建某标的某组时刻的 v2 快照到临时目录，与本树 v3 逐月逐时刻比较。
用法：python -B old_snap.py <base 树的 IB2 目录> <临时缓存目录> SOXL 13:30,15:50
base 树里的 data 临时联接回本树（同 bitcheck），跑完拆掉。"""
import os
import subprocess
import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]

CHILD = r"""
import sys
from datetime import time as dtime
from pathlib import Path
root, cache, sym, mins = sys.argv[1:5]
sys.path[:0] = [root, root + "/download"]
from scripts import spec
from scripts.engine import market as mk
mk.CACHE = Path(cache)
a, b = spec.WINDOWS["FULL"]
ms = tuple(dtime(*map(int, s.split(":"))) for s in mins.split(","))
print("old", sym, mk._minute_snapshots(sym, ms, a, b).height, mk.__file__)
"""


def main():
    broot, cache, sym, mins = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4]
    sys.path[:0] = [str(IB2), str(IB2 / "download")]
    from scripts import bitcheck as B
    link = broot / "data"
    B._link(Path(os.path.realpath(IB2 / "data")), link)
    try:
        subprocess.run([sys.executable, "-B", "-c", CHILD, str(broot), str(cache), sym, mins], check=True)
    finally:
        os.rmdir(link)
    import polars as pl
    from datetime import time as dtime
    tag = "-".join(f"{int(s.split(':')[0]):02d}{int(s.split(':')[1]):02d}" for s in sorted(mins.split(",")))
    new_dir = IB2 / "scripts" / "_cache" / "minute"
    n = bad = 0
    for old in sorted((cache / "minute").glob(f"{sym}_{tag}_v2_*.parquet")):
        ym = old.stem.rsplit("_", 1)[1]
        x = pl.read_parquet(old)
        for m in tag.split("-"):
            ys = list(new_dir.glob(f"{sym}_{m}_v3_{ym}_*.parquet"))
            y = pl.read_parquet(ys[0]) if len(ys) == 1 else None
            n += 1
            if y is None or not x.filter(pl.col("minute") == dtime(int(m[:2]), int(m[2:]))).equals(y):
                bad += 1
                print("DIFF", old.name, m, len(ys))
    print(f"old-code v2 vs v3: {n} minute-month files, {bad} differ")


if __name__ == "__main__":
    main()
