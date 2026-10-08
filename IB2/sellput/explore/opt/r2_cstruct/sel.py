"""选择：dual 数与 frontier gain；写 out/selection_*.csv。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import polars as pl
OUT = Path(__file__).resolve().parent / "out"
pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(24); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(2)
KEY = ["basis", "slip", "capital"]


def frontier_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def select(df, ref_label, front_label, fams):
    ref = df.filter(pl.col("label") == ref_label).select(*KEY, pl.col("cagr").alias("r_cagr"), pl.col("dd").alias("r_dd"))
    fr = df.filter(pl.col("label") == front_label)
    rows = []
    for fam in fams:
        d = df.filter(pl.col("label") == fam).join(ref, on=KEY)
        for r in d.iter_rows(named=True):
            f = fr.filter((pl.col("basis") == r["basis"]) & (pl.col("slip") == r["slip"]) & (pl.col("capital") == r["capital"]))
            fd = frontier_dd(list(zip(f["cagr"], f["dd"])), r["cagr"])
            rows.append(dict(fam=fam, k=r["k"], basis=r["basis"], slip=r["slip"], capital=r["capital"], cagr=r["cagr"], dd=r["dd"],
                             r_cagr=r["r_cagr"], r_dd=r["r_dd"], dual=(r["cagr"] > r["r_cagr"]) and (r["dd"] >= r["r_dd"] - 1e-12),
                             gain_pp=None if fd is None else (r["dd"] - fd) * 100, cuts=r["cuts"]))
    g = pl.DataFrame(rows, infer_schema_length=None)
    s = (g.group_by("fam", "k").agg(pl.col("dual").sum().alias("dual"), (pl.col("cagr") > pl.col("r_cagr")).sum().alias("cagr+"),
                                    (pl.col("dd") >= pl.col("r_dd") - 1e-12).sum().alias("dd_ok"),
                                    (pl.col("gain_pp") > 0).sum().alias("n_gain+"), pl.col("gain_pp").is_null().sum().alias("n_none"),
                                    pl.col("gain_pp").min().alias("min_gain"), pl.col("gain_pp").median().alias("med_gain"),
                                    pl.col("cagr").median().alias("med_cagr"), pl.col("dd").median().alias("med_dd"),
                                    pl.col("cuts").mean().alias("cuts"))
         .sort("fam", "k"))
    return g, s


def choose(s, fam):
    d = s.filter(pl.col("fam") == fam).with_columns(pl.col("min_gain").fill_null(-99.0))
    b = d.sort(["dual", "min_gain"], descending=True).row(0, named=True)
    return b


def main():
    out = {}
    p1 = pl.read_csv(OUT / "p1.csv")
    p2 = pl.read_csv(OUT / "p2.csv")
    g1, s1 = select(p1, "B4", "B4s", ["CB", "CB4", "Cu"])
    g2, s2 = select(p2, "A", "As", ["CA", "CA4", "A5", "Cu"])
    g1.write_csv(OUT / "gain_part1.csv"); g2.write_csv(OUT / "gain_part2.csv")
    s1.write_csv(OUT / "selection_part1.csv"); s2.write_csv(OUT / "selection_part2.csv")
    import json
    sel = {}
    for s, fams in ((s1, ["CB", "CB4"]), (s2, ["CA", "CA4", "A5"])):
        for fam in fams:
            print(fam); print(s.filter(pl.col("fam") == fam).drop("fam"))
            b = choose(s, fam); sel[fam] = b["k"]
            print("chosen", fam, b["k"], "dual", b["dual"], "min_gain", b["min_gain"], "n_gain+", b["n_gain+"], "n_none", b["n_none"])
    (OUT / "selected.json").write_text(json.dumps(sel))


if __name__ == "__main__":
    main()
