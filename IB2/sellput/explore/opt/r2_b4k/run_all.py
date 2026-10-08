import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def main():
    from lib import S
    caps = S.TAIL_CAP["B4"]
    b4w = dict(S.TIERS["B4"])
    jobs = []
    for cd in COND12:
        for m in MS:
            jobs.append(("B4m", m, wts(m), caps, cd))
            jobs.append(("B4m2", m, wts(m, 0.20), caps, cd))
        jobs.append(("B4", 1.0, b4w, caps, cd))
        for k in KS:
            jobs.append(("B4s", k, {n: v * k for n, v in b4w.items()}, scale_caps(caps, k), cd))
    print(len(jobs), flush=True)
    run_jobs(jobs, "p")


if __name__ == "__main__":
    main()
