"""选定 k 的对比报告：12 条件表、邻域、REP、尾部。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import polars as pl

pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(30); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(3)
CHOSEN = [("CB", 1.10, "B4"), ("CB4", 1.22, "B4"), ("CA", 0.82, "A"), ("CA4", 0.86, "A"), ("A5", 0.94, "A"), ("CA4", 1.02, "A")]
KEY = ["basis", "slip", "capital"]


def nb(args):
    import tail
    from lib import CAL, SPOT, S, metrics, trades
    from robust import draws
    label, w, scen, caps, cap = args
    d = defs_of(w)
    out = []
    for wi, ck in draws(w, 40):
        tr, sym = trades(d, wi, 0.5)
        eq, _, _ = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, scen or S.TAIL_SCEN, scale_caps(caps, ck))
        out.append(metrics(eq.with_columns(pl.col("equity") / cap)))
    return label, cap, out


def cfgs():
    from lib import S
    fs = fine_scen()
    capsA = {int(k): tuple(v) for k, v in json.loads((OUT / "caps_A_fine.json").read_text()).items()}
    c = {"B4": (weights("B4"), S.tail_scen("B4"), S.TAIL_CAP["B4"]), "A": (weights("A"), None, None)}
    for fam, k, ref in CHOSEN:
        extra = fam.endswith("4") and fam != "A5"
        if fam == "A5":
            w = {**weights("A", k), "iwm_fri2": 0.10}
        else:
            w = weights("C", k, extra)
        c[f"{fam}@{k}"] = (w, fs, S.TAIL_CAP["B4L"] if ref == "B4" else capsA)
    c["Cu@1.24"] = (weights("C", 1.24), None, None)
    c["Cu@0.84"] = (weights("C", 0.84), None, None)
    return c


def main():
    p = pl.concat([pl.read_csv(OUT / "p1.csv"), pl.read_csv(OUT / "p2.csv")], how="diagonal_relaxed")
    from lib import S
    fs = fine_scen()
    capsA = {int(k): tuple(v) for k, v in json.loads((OUT / "caps_A_fine.json").read_text()).items()}
    cols = ["cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "cuts"]
    allrows = []
    for fam, k, ref in CHOSEN:
        c = p.filter((pl.col("label") == fam) & (pl.col("k") == k)).select(*KEY, *cols)
        r = p.filter(pl.col("label") == ref).select(*KEY, *cols)
        j = c.join(r, on=KEY, suffix="_ref").sort(KEY)
        j = j.with_columns(pl.lit(f"{fam}@{k}").alias("cand"), pl.lit(ref).alias("ref"))
        allrows.append(j)
        print(f"\n=== {fam}@{k} vs {ref}: 12 conditions ===")
        print(j.select("basis", "slip", "capital", *[pl.col(x) for x in ("cagr", "cagr_ref", "dd", "dd_ref", "calmar", "calmar_ref", "sharpe", "sharpe_ref",
                                                                     "P0", "P0_ref", "DEV", "DEV_ref", "REP", "REP_ref", "REP_dd", "REP_dd_ref", "worst_m", "worst_m_ref", "cuts")]))
    pl.concat(allrows).write_csv(OUT / "headtohead_12.csv")

    # Cu 对比：同 k 无上限 vs 有上限（25k readme 0.5）
    print("\n=== cap cost: uncapped Cu(k) vs capped, $25k readme slip0.5 / median of 12 ===")
    rows = []
    for fam, k, ref in [("CB", 1.10, "B4"), ("CB", 1.24, "B4"), ("CB4", 1.22, "B4"), ("CA", 0.82, "A"), ("CA", 0.84, "A"), ("CA4", 0.86, "A")]:
        for lab in (fam, "Cu"):
            d = p.filter((pl.col("label") == lab) & (pl.col("k") == k) & ~((pl.col("label") == "Cu") & False))
            if lab == "Cu":
                d = d.filter(pl.col("k") == k)
            if lab == "Cu" and fam.endswith("4"):
                continue
            b = d.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
            if b.height:
                rows.append(dict(cfg=f"{lab}@{k}", ref=ref, cagr25=b["cagr"][0], dd25=b["dd"][0], cuts25=b["cuts"][0], med_cagr=d["cagr"].median(), med_dd=d["dd"].median(), med_cuts=d["cuts"].median()))
    print(pl.DataFrame(rows))
    r0 = p.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000) & pl.col("label").is_in(["B4", "A"])).select("label", "cagr", "dd")
    print(r0)

    # 邻域
    C = cfgs()
    jobs = [(n, w, sc, cp, cap) for n, (w, sc, cp) in C.items() for cap in (25_000, 1_000_000)]
    with Pool(10) as pool:
        res = pool.map(nb, jobs)
    rows = []
    for label, cap, o in res:
        a = lambda key: np.array([m[key] for m in o[1:]])  # noqa: E731
        rows.append(dict(cfg=label, capital=cap, pt_cagr=o[0]["cagr"], pt_dd=o[0]["dd"], nb_cagr_med=np.median(a("cagr")), nb_dd_med=np.median(a("dd")),
                         nb_dd_p10=np.quantile(a("dd"), .1), nb_calmar_med=np.median(a("calmar")), nb_calmar_p10=np.quantile(a("calmar"), .1),
                         nb_REP_med=np.median(a("REP")), nb_REPdd_med=np.median(a("REP_dd")), pt_REP=o[0]["REP"], pt_REP_dd=o[0]["REP_dd"]))
    n = pl.DataFrame(rows)
    n.write_csv(OUT / "neighbourhood.csv")
    print("\n=== neighbourhood (40 draws, slip 0.5, readme) ===")
    print(n)

    # 尾部
    print("\n=== tail: max over 34 fine scen of (|worst book| - cap); <=0 means within cap; per weekday over 12 conditions ===")
    capsfor = {"B4": S.TAIL_CAP["B4L"], "A": capsA}
    trows = []
    for fam, k, ref in CHOSEN:
        for lab, kk in ((fam, k), (ref, 1.0)):
            d = p.filter((pl.col("label") == lab) & (pl.col("k") == kk))
            for wd in WDS:
                W = np.array([json.loads(x) for x in d[f"bw{wd}"]])        # 12 x 39
                worst = -W.min(axis=0)                                    # 39
                cap = np.array(capsfor[ref][wd])
                trows.append(dict(cfg=f"{lab}@{kk}", vs=ref, wd=wd, max_excess_fine=float((worst[:34] - cap).max()),
                                  **{f"h{i}": float(worst[34 + i]) for i in range(5)}))
    T = pl.DataFrame(trows)
    T.write_csv(OUT / "tail_check.csv")
    print(T)
    print("\nHIST5 scenarios (IWM,SPY drop):", HIST5)
    # 哪些情景让 Cu 超过 B4L 上限
    for k in (1.24,):
        d = p.filter((pl.col("label") == "Cu") & (pl.col("k") == k))
        for wd in WDS:
            W = -np.array([json.loads(x) for x in d[f"bw{wd}"]]).min(axis=0)
            cap = np.array(S.TAIL_CAP["B4L"][wd])
            ex = [(fs[i], round(float(W[i] - cap[i]), 3)) for i in range(34) if W[i] > cap[i] + 1e-9]
            print(f"Cu@{k} wd{wd}: uncapped worst exceeds B4L cap in {len(ex)}/34 scen; largest:", sorted(ex, key=lambda x: -x[1])[:6])
    # CB 的 CAGR 上限
    b4 = p.filter(pl.col("label") == "B4").select(*KEY, pl.col("cagr").alias("b4"))
    for lab in ("CB", "CB4"):
        m = p.filter(pl.col("label") == lab).group_by(KEY).agg(pl.col("cagr").max().alias("mx")).join(b4, on=KEY)
        print(lab, "max-over-k CAGR minus B4 CAGR, per condition (pp):", sorted(((m["mx"] - m["b4"]) * 100).round(1).to_list()))


if __name__ == "__main__":
    main()
