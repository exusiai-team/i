import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import polars as pl
p = pl.concat([pl.read_csv(OUT / "p1.csv"), pl.read_csv(OUT / "p2.csv")], how="diagonal_relaxed")
fs = fine_scen()
want = [(0.01, 0.01), (0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.12, 0.12), (0.06, 0.03)]
def worst(lab, k, wd):
    d = p.filter((pl.col("label") == lab) & (pl.col("k") == k))
    return -np.array([json.loads(x) for x in d[f"bw{wd}"]]).min(axis=0)
for cand, k, ref in (("Cu", 1.24, "B4"), ("Cu", 0.84, "A")):
    for wd in WDS:
        c, r = worst(cand, k, wd), worst(ref, 1.0, wd)
        print(f"{cand}@{k} vs {ref} wd{wd}  (cand/ref, worst book as % equity over 12 cond)")
        print("  " + "  ".join(f"{s}:{c[fs.index(s)]*100:.0f}/{r[fs.index(s)]*100:.0f}" for s in want))
for i, s in enumerate(HIST5):
    pass
for cand, k, ref in (("Cu", 1.24, "B4"), ("Cu", 0.84, "A")):
    for wd in WDS:
        c, r = worst(cand, k, wd), worst(ref, 1.0, wd)
        print(f"{cand}@{k} vs {ref} wd{wd} HIST5:", [f"{c[34+i]*100:.0f}/{r[34+i]*100:.0f}" for i in range(5)])
