"""Part 2：C 结构在 A 的细网格上限下（CA, CA4）、A5、A 参照、A 前沿（A×k' 无上限）、Cu 无上限。缓存 out/p2.csv。"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

rng = lambda a, b, s: [round(a + s * i, 3) for i in range(int(round((b - a) / s)) + 1)]  # noqa: E731


def main():
    fs = fine_scen()
    capsA = {int(k): tuple(v) for k, v in json.loads((OUT / "caps_A_fine.json").read_text()).items()}
    jobs = []
    for cd in COND12:
        jobs.append(("A", 1.0, weights("A"), fs, None, cd))
        for k in rng(0.70, 1.10, 0.02):
            jobs.append(("CA", k, weights("C", k), fs, capsA, cd))
            jobs.append(("CA4", k, weights("C", k, True), fs, capsA, cd))
            jobs.append(("Cu", k, weights("C", k), None, None, cd))
        for k in rng(0.90, 1.00, 0.02):
            jobs.append(("A5", k, {**weights("A", k), "iwm_fri2": 0.10}, fs, capsA, cd))
        for k in rng(0.60, 1.60, 0.02):
            jobs.append(("As", k, weights("A", k), None, None, cd))
    print(len(jobs), "jobs", flush=True)
    run_jobs(jobs, "p2")


if __name__ == "__main__":
    main()
