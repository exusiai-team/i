"""r3_gapaware.csv 的选 k 与晋级判定（规则见 r3_gapaware.py 文档字符串）。"""
from __future__ import annotations

import polars as pl

import common as C

KEY = ["basis", "slip", "capital"]


def main():
    df = pl.read_csv(C.OUT / "r3_gapaware.csv")
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250)
    med = df.group_by("label", "parent", "fam", "p", "k", "kind").agg(
        pl.col("cagr").median(), pl.col("dd").median(), pl.col("calmar").median(), pl.col("REP").median())
    base = df.filter(pl.col("fam") == "base").select("parent", "kind", *KEY, pcagr="cagr", pdd="dd")
    pick = []
    for (parent, fam, p), g in med.filter((pl.col("fam") != "base") & (pl.col("kind") == "readme")).group_by(
            "parent", "fam", "p"):
        tdd = med.filter((pl.col("label") == parent) & (pl.col("kind") == "readme"))["dd"][0]
        pick.append(g.with_columns(gap=(pl.col("dd") - tdd).abs()).sort("gap", "k").row(0, named=True)["label"])
    rows = []
    for lab in pick:
        x = df.filter(pl.col("label") == lab).join(base, on=["parent", "kind", *KEY])
        x = x.with_columns(win=(pl.col("cagr") > pl.col("pcagr")) & (pl.col("dd") >= pl.col("pdd") - 1e-9))
        r = {"label": lab}
        for kind in ("readme", "gapfill", "gap25"):
            y = x.filter(pl.col("kind") == kind)
            r[f"{kind}_win"] = f"{int(y['win'].sum())}/{len(y)}"
            r[f"{kind}_cagr"] = round(float(y["cagr"].median()), 3)
            r[f"{kind}_dd"] = round(float(y["dd"].median()), 4)
            r[f"{kind}_dcagr"] = round(float((y["cagr"] - y["pcagr"]).median()), 3)
        rows.append(r)
    out = pl.DataFrame(rows).sort("label")
    print(med.filter(pl.col("fam") == "base").sort("kind", "label").with_columns(pl.col(pl.Float64).round(4)))
    print(out)
    out.write_csv(C.OUT / "r3_picks.csv")


if __name__ == "__main__":
    main()
