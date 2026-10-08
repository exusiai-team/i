import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import polars as pl
from report import CHOSEN, KEY
p = pl.concat([pl.read_csv(OUT / "p1.csv"), pl.read_csv(OUT / "p2.csv")], how="diagonal_relaxed")
from lib import S
fs = fine_scen()
capsA = {int(k): tuple(v) for k, v in json.loads((OUT / "caps_A_fine.json").read_text()).items()}
capsfor = {"B4": S.TAIL_CAP["B4L"], "A": capsA}
for fam, k, ref in CHOSEN:
    d = p.filter((pl.col("label") == fam) & (pl.col("k") == k))
    for wd in WDS:
        W = -np.array([json.loads(x) for x in d[f"bw{wd}"]])[:, :34]
        cap = np.array(capsfor[ref][wd])
        ex = W - cap
        nviol = int((ex.max(axis=0) > 1e-9).sum())
        idx = np.argsort(-ex.max(axis=0))[:3]
        cond = [(d["basis"][int(ex[:, i].argmax())], d["slip"][int(ex[:, i].argmax())], d["capital"][int(ex[:, i].argmax())]) for i in idx]
        print(f"{fam}@{k} vs {ref} wd{wd}: violating scen {nviol}/34; top:", [(fs[i], round(float(ex[:, i].max()), 3), round(float(cap[i]), 3)) for i in idx])
