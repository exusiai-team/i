"""Step 4b：README 基准对比 + 同回撤比较。"""
import sys
from pathlib import Path
import numpy as np
import polars as pl
OUT = Path(__file__).resolve().parent / "out"
pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
cols = ["label", "k", "capital", "cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "cuts", "bw0", "bw4"]


def main():
    g = pl.concat([pl.read_csv(OUT / f"grid_{t}.csv") for t in ("A", "C", "B4")])
    f = pl.read_csv(OUT / "fine.csv")
    base = g.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    sel = [("A3", 1.0), ("A4", 1.0), ("A3", 1.04), ("A4", 1.04), ("C3", 1.0), ("C4", 1.0), ("C4", 1.08), ("C3", 1.04)]
    rows = [base.filter((pl.col("label") == l) & (pl.col("k") == k)) for l, k in sel]
    hh = pl.concat(rows).select(cols)
    hh.write_csv(OUT / "headtohead.csv")
    print(hh)
    # 同回撤
    res = []
    for cap in (25_000, 100_000, 1_000_000):
        F = f.filter(pl.col("capital") == cap)
        tgt = {}
        for t in ("A", "C"):
            r = F.filter((pl.col("label") == f"{t}3") & (pl.col("k") == 1.0)).row(0, named=True)
            tgt[t] = (r["dd"], r["cagr"])
        for t in ("A", "C"):
            dd0, cg0 = tgt[t]
            for fam in ("A3", "A4", "C3", "C4", "Au", "Cu", "B4s", "B4k"):
                d = F.filter(pl.col("label") == fam).sort("k")
                ok = d.filter(pl.col("dd") >= dd0 - 1e-12)
                if ok.height == 0:
                    res.append(dict(capital=cap, target=t, fam=fam, target_dd=dd0, base_cagr=cg0, k=None)); continue
                b = ok.sort("cagr", descending=True).row(0, named=True)
                # 插值 CAGR（按 dd 单调化近似）
                dds, cgs = d["dd"].to_numpy(), d["cagr"].to_numpy()
                o = np.argsort(dds)
                interp = float(np.interp(dd0, dds[o], cgs[o])) if dds[o][0] <= dd0 <= dds[o][-1] else None
                res.append(dict(capital=cap, target=t, fam=fam, target_dd=dd0, base_cagr=cg0, k=b["k"], interp_cagr=interp,
                                cagr=b["cagr"], dd=b["dd"], calmar=b["calmar"], sharpe=b["sharpe"], REP=b["REP"], REP_dd=b["REP_dd"],
                                d_cagr_pp=(b["cagr"] - cg0) * 100, cuts=b["cuts"]))
    m = pl.DataFrame(res, infer_schema_length=None)
    m.write_csv(OUT / "matched_dd.csv")
    print(m.select("capital", "target", "fam", "target_dd", "base_cagr", "k", "interp_cagr", "cagr", "dd", "d_cagr_pp", "REP", "REP_dd", "cuts"))


if __name__ == "__main__":
    main()
