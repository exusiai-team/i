"""全部点：底（带自己细网格上限）、底×k' 无上限前沿、(底, 填充, k) 候选。缓存 out/pts_<base>.csv。用法：run_all.py A|A4"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def main(base):
    from lib import stream_def
    fs = fine_scen()
    caps = load_caps(base)
    jobs = []
    for cd in COND12:
        w = base_w(base); d = {n: stream_def(n) for n in w}
        jobs.append((base, 1.0, w, d, fs, caps, cd))
        for i in range(51):
            k = round(0.6 + 0.02 * i, 2)
            w = base_w(base, k); d = {n: stream_def(n) for n in w}
            jobs.append((base + "_front", k, w, d, None, None, cd))
        for f in FILLERS:
            for k in KS:
                w, d = cand(base, f, k)
                jobs.append((f"{base}+{f}", k, w, d, fs, caps, cd))
    print(len(jobs), "jobs", flush=True)
    run_jobs(jobs, f"pts_{base}")


if __name__ == "__main__":
    main(sys.argv[1])
