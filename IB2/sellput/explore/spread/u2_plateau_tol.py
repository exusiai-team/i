"""u2_final_grid.csv 的后处理：平台宽度 tol 取 0.05 / 0.10 / 0.15 / 0.20 时，每个旋钮在 old / U 下"平台中间"选中哪个值、FINAL 值是否仍在平台上。
（笔记只说"取参数平台的中间"，没给 tol；u2_final_grid.py 用 0.10，这里看结论对 tol 是否敏感。）输出 u2_plateau_tol.csv。
用法：PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_plateau_tol.py"""
import numpy as np, polars as pl
from pathlib import Path
HERE = Path(__file__).resolve().parent
d = pl.read_csv(HERE / "u2_final_grid.csv", infer_schema_length=None).filter(pl.col("knob") != "csp")
rows = []
for knob in d["knob"].unique(maintain_order=True):
    for basis in ("old", "U"):
        g = d.filter((pl.col("knob") == knob) & (pl.col("basis") == basis))
        sh = g["sh_min"].fill_nan(None).fill_null(-9).to_list(); lab = g["value"].cast(pl.String).to_list(); fin = g["is_final"].to_list()
        ib, i_fin = int(np.argmax(sh)), fin.index(True)
        r = dict(knob=knob, basis=basis, final=lab[i_fin], best=lab[ib])
        for tol in (0.05, 0.10, 0.15, 0.20):
            lo = hi = ib
            while lo > 0 and sh[lo - 1] >= sh[ib] - tol: lo -= 1
            while hi < len(sh) - 1 and sh[hi + 1] >= sh[ib] - tol: hi += 1
            r[f"mid_{tol:.2f}"] = lab[(lo + hi) // 2]; r[f"fin_in_{tol:.2f}"] = lo <= i_fin <= hi
        rows.append(r)
out = pl.DataFrame(rows); out.write_csv(HERE / "u2_plateau_tol.csv")
pl.Config.set_tbl_rows(100); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
print(out)
