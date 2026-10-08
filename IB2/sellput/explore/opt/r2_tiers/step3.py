"""Step 3：frontier gain 与选 k（规则事先固定）。"""
import sys
from pathlib import Path
import numpy as np
import polars as pl
sys.path.insert(0, str(Path(__file__).resolve().parent))
OUT = Path(__file__).resolve().parent / "out"


def frontier_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def main():
    out, sel = [], {}
    for t in ("A", "C"):
        g = pl.read_csv(OUT / f"grid_{t}.csv")
        u = g.filter(pl.col("label") == f"{t}u")
        for fam in (f"{t}3", f"{t}4"):
            rows = []
            for r in g.filter(pl.col("label") == fam).iter_rows(named=True):
                uu = u.filter((pl.col("basis") == r["basis"]) & (pl.col("slip") == r["slip"]) & (pl.col("capital") == r["capital"]))
                fd = frontier_dd(list(zip(uu["cagr"], uu["dd"])), r["cagr"])
                rows.append({**r, "gain_pp": None if fd is None else (r["dd"] - fd) * 100})
            d = pl.DataFrame(rows, infer_schema_length=None)
            d.write_csv(OUT / f"gain_{fam}.csv")
            s = (d.group_by("k").agg((pl.col("gain_pp") > 0).sum().alias("n_pos"), pl.col("gain_pp").is_null().sum().alias("n_none"),
                                     pl.col("gain_pp").min().alias("min_gain"), pl.col("gain_pp").median().alias("med_gain"),
                                     pl.col("cuts").mean().alias("cuts_mean")).sort("k"))
            s = s.with_columns(pl.lit(fam).alias("fam"))
            out.append(s)
            ok = s.filter(pl.col("n_pos") == 12)
            sel[fam] = float(ok.sort("min_gain", descending=True)["k"][0]) if ok.height else None
            with pl.Config(tbl_rows=40, float_precision=2):
                print(fam, "selected k:", sel[fam]); print(s.drop("fam"))
    pl.concat(out).write_csv(OUT / "selection.csv")
    import json; (OUT / "selected.json").write_text(json.dumps(sel))


if __name__ == "__main__":
    main()
