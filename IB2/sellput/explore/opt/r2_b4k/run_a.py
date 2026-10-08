"""Chunk a: B4m(m) and B4m2(m)."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def main():
    from lib import S
    caps = S.TAIL_CAP["B4"]
    jobs = [("B4m", m, wts(m), caps, cd) for cd in COND12 for m in MS]
    t = time.time()
    run_jobs(jobs[:12], "test")
    print("12 jobs", time.time() - t, flush=True)
    run_jobs(jobs, "pa")
    print("done", time.time() - t)


if __name__ == "__main__":
    main()
