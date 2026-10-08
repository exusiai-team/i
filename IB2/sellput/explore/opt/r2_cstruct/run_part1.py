"""Part 1：C 结构在 B4 细网格上限下（CB, CB4）+ B4 参照 + B4s 前沿 + Cu 无上限。缓存 out/p1.csv。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

rng = lambda a, b, s: [round(a + s * i, 3) for i in range(int(round((b - a) / s)) + 1)]  # noqa: E731


def main():
    from lib import S
    fs = fine_scen()
    capsL = S.TAIL_CAP["B4L"]
    jobs = []
    for cd in COND12:
        jobs.append(("B4", 1.0, weights("B4"), S.tail_scen("B4"), S.TAIL_CAP["B4"], cd))
        for k in rng(1.10, 1.60, 0.02):
            jobs.append(("CB", k, weights("C", k), fs, capsL, cd))
            jobs.append(("CB4", k, weights("C", k, True), fs, capsL, cd))
            jobs.append(("Cu", k, weights("C", k), None, None, cd))
        for k in rng(0.80, 1.30, 0.02):
            jobs.append(("B4s", k, weights("B4", k), S.tail_scen("B4"), scale_caps(S.TAIL_CAP["B4"], k), cd))
    print(len(jobs), "jobs", flush=True)
    run_jobs(jobs, "p1")


if __name__ == "__main__":
    main()
