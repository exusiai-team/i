import importlib.util, sys
from pathlib import Path
H = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("cs_sel", H.parent / "r2_cstruct" / "sel.py")
cs = importlib.util.module_from_spec(spec); spec.loader.exec_module(cs)
import polars as pl
OUT = H / "out"
pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(24); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
p = pl.read_csv(OUT / "p.csv")
b4 = p.filter(pl.col("label") == "B4"); m114 = p.filter((pl.col("label") == "B4m") & (pl.col("k") == 1.14))
key = ["basis", "slip", "capital"]
j = b4.join(m114, on=key, suffix="_m")
print("repro B4 vs B4m(1.14): max |dcagr|", (j["cagr"] - j["cagr_m"]).abs().max(), "max |ddd|", (j["dd"] - j["dd_m"]).abs().max())
r = b4.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25000))
print("B4 $25k 0.5 readme:", r["cagr"][0], r["dd"][0], "cuts", r["cuts"][0])
g, s = cs.select(p, "B4", "B4s", ["B4m", "B4m2"])
g.write_csv(OUT / "gain.csv"); s.write_csv(OUT / "selection.csv")
for fam in ("B4m", "B4m2"):
    print(fam); print(s.filter(pl.col("fam") == fam).drop("fam"))
    b = cs.choose(s, fam)
    print("chosen", fam, b["k"], "dual", b["dual"], "min_gain", b["min_gain"], "n_gain+", b["n_gain+"], "n_none", b["n_none"])
