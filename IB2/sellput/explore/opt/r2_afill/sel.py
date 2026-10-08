"""选择：每个 (底, 填充) 的 dual 与前沿增益；写 out/selection_*.csv、out/selected.json。"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import polars as pl
from common import FILLERS, KS, OUT
pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(24); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
KEY = ["basis", "slip", "capital"]
EPS = 1e-12


def frontier_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def gains(df, base, ref):
    """df 含底的全部点；ref = 对照点 DataFrame(KEY + r_cagr, r_dd)。"""
    fr = df.filter(pl.col("label") == base + "_front")
    rows = []
    for f in FILLERS:
        d = df.filter(pl.col("label") == f"{base}+{f}").join(ref, on=KEY)
        for r in d.iter_rows(named=True):
            ff = fr.filter((pl.col("basis") == r["basis"]) & (pl.col("slip") == r["slip"]) & (pl.col("capital") == r["capital"]))
            fd = frontier_dd(list(zip(ff["cagr"], ff["dd"])), r["cagr"])
            rows.append(dict(base=base, filler=f, k=r["k"], basis=r["basis"], slip=r["slip"], capital=r["capital"], cagr=r["cagr"], dd=r["dd"],
                             r_cagr=r["r_cagr"], r_dd=r["r_dd"], dual=(r["cagr"] > r["r_cagr"]) and (r["dd"] >= r["r_dd"] - EPS),
                             gain_pp=None if fd is None else (r["dd"] - fd) * 100, cuts=r["cuts"]))
    return pl.DataFrame(rows, infer_schema_length=None)


def summarise(g):
    return (g.group_by("base", "filler", "k").agg(
        pl.col("dual").sum().alias("dual"), (pl.col("cagr") > pl.col("r_cagr")).sum().alias("cagr+"),
        (pl.col("dd") >= pl.col("r_dd") - EPS).sum().alias("dd_ok"), (pl.col("gain_pp") > 0).sum().alias("n_gain+"),
        pl.col("gain_pp").is_null().sum().alias("n_none"), pl.col("gain_pp").min().alias("min_gain"),
        pl.col("gain_pp").median().alias("med_gain"), pl.col("cagr").median().alias("med_cagr"), pl.col("dd").median().alias("med_dd"),
        pl.col("cuts").mean().alias("cuts")).sort("base", "filler", "k"))


def choose(s, base, filler):
    d = s.filter((pl.col("base") == base) & (pl.col("filler") == filler)).with_columns(pl.col("min_gain").fill_null(-99.0))
    return d.sort(["dual", "min_gain"], descending=True).row(0, named=True)


def main():
    sel, tabs, gall = {}, [], []
    for base in ("A", "A4"):
        df = pl.read_csv(OUT / f"pts_{base}.csv")
        ref = df.filter(pl.col("label") == base).select(*KEY, pl.col("cagr").alias("r_cagr"), pl.col("dd").alias("r_dd"))
        g = gains(df, base, ref)
        s = summarise(g)
        gall.append(g); tabs.append(s)
        print(f"\n===== base {base}: all (filler, k) =====")
        for f in FILLERS:
            print(f); print(s.filter(pl.col("filler") == f).drop("base", "filler"))
        rows = []
        for f in FILLERS:
            b = choose(s, base, f)
            rows.append({**b, "beats_base": b["dual"] >= 10 and b["n_gain+"] == 12})
        sel[base] = pl.DataFrame(rows)
        print(f"\n--- chosen per filler, base {base} ---"); print(sel[base].drop("base"))
    pl.concat(gall).write_csv(OUT / "gain_all.csv")
    pl.concat(tabs).write_csv(OUT / "selection_all.csv")
    pl.concat(list(sel.values())).write_csv(OUT / "selection_chosen.csv")

    # A：以 A5 为在位；别的填充要在选定 k 上对 A5 本身 dual >= 10/12
    dA = pl.read_csv(OUT / "pts_A.csv")
    a5 = dA.filter((pl.col("label") == "A+iwm_fri2") & (pl.col("k") == 0.94)).select(*KEY, pl.col("cagr").alias("r_cagr"), pl.col("dd").alias("r_dd"))
    rows = []
    for r in sel["A"].iter_rows(named=True):
        d = dA.filter((pl.col("label") == f"A+{r['filler']}") & (pl.col("k") == r["k"])).join(a5, on=KEY)
        dual = int(((d["cagr"] > d["r_cagr"]) & (d["dd"] >= d["r_dd"] - EPS)).sum())
        rows.append(dict(filler=r["filler"], k=r["k"], dual_vs_A5=dual, cagr_plus=int((d["cagr"] > d["r_cagr"]).sum()), dd_ok=int((d["dd"] >= d["r_dd"] - EPS).sum())))
    inc = pl.DataFrame(rows)
    print("\n--- A: chosen (filler,k) vs A5 incumbent (iwm_fri2,0.94) ---"); print(inc)
    inc.write_csv(OUT / "incumbent_A.csv")
    repl = inc.filter((pl.col("dual_vs_A5") >= 10) & (pl.col("filler") != "iwm_fri2"))
    winA = ("iwm_fri2", 0.94) if repl.height == 0 else tuple(repl.sort("dual_vs_A5", descending=True).row(0)[:2])
    # A4：能 beat base 的里面按 dual、min_gain 排
    s4 = sel["A4"].filter(pl.col("beats_base")) if sel["A4"]["beats_base"].any() else sel["A4"]
    b4 = s4.sort(["dual", "min_gain"], descending=True).row(0, named=True)
    win = {"A": list(winA), "A4": [b4["filler"], b4["k"]], "A4_beats_base_any": bool(sel["A4"]["beats_base"].any()),
           "A_chosen": {r["filler"]: r["k"] for r in sel["A"].iter_rows(named=True)}, "A4_chosen": {r["filler"]: r["k"] for r in sel["A4"].iter_rows(named=True)}}
    print("\nWINNERS", win)
    (OUT / "selected.json").write_text(json.dumps(win))


if __name__ == "__main__":
    main()
