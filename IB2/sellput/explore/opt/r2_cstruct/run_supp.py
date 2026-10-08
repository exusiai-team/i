"""补充（不改变预注册选择）：CB/CB4 向下延伸 k=0.70..1.08；A 的前沿延伸到 k'=2.60。缓存 out/p1b.csv, p2b.csv。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

rng = lambda a, b, s: [round(a + s * i, 3) for i in range(int(round((b - a) / s)) + 1)]  # noqa: E731


def main():
    from lib import S
    fs = fine_scen()
    jobs = []
    for cd in COND12:
        for k in rng(0.70, 1.08, 0.02):
            jobs.append(("CB", k, weights("C", k), fs, S.TAIL_CAP["B4L"], cd))
            jobs.append(("CB4", k, weights("C", k, True), fs, S.TAIL_CAP["B4L"], cd))
    run_jobs(jobs, "p1b")
    jobs = [("As", k, weights("A", k), None, None, cd) for cd in COND12 for k in rng(1.62, 2.60, 0.02)]
    run_jobs(jobs, "p2b")


if __name__ == "__main__":
    main()
