"""选定配置的对比：12 条件、邻域、尾部；A4 赢家 vs A5。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
import polars as pl
pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(30); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(3)
KEY = ["basis", "slip", "capital"]
COLS = ["cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "cuts"]
SEL = json.loads((OUT / "selected.json").read_text())


def nb(args):
    import tail
    from lib import CAL, SPOT, S, metrics, trades
    from robust import draws
    label, w, d, caps, cap = args
    fs = fine_scen()
    out = []
    for wi, ck in draws(w, 40):
        tr, sym = trades(d, wi, 0.5)
        eq, _, _ = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, fs, {wd: tuple(c * ck for c in v) for wd, v in caps.items()})
        out.append(metrics(eq.with_columns(pl.col("equity") / cap)))
    return label, cap, out


def main():
    from lib import stream_def
    p = pl.concat([pl.read_csv(OUT / "pts_A.csv").with_columns(pl.lit("A").alias("b")), pl.read_csv(OUT / "pts_A4.csv").with_columns(pl.lit("A4").alias("b"))])
    capsd = {"A": load_caps("A"), "A4": load_caps("A4")}
    fs = fine_scen()
    cfg = {"A": ("A", SEL["A"][0], SEL["A"][1]), "A4": ("A4", SEL["A4"][0], SEL["A4"][1])}
    allrows = []
    for tag, (base, f, k) in cfg.items():
        c = p.filter((pl.col("b") == base) & (pl.col("label") == f"{base}+{f}") & (pl.col("k") == k)).select(*KEY, *COLS)
        r = p.filter((pl.col("b") == base) & (pl.col("label") == base)).select(*KEY, *COLS)
        j = c.join(r, on=KEY, suffix="_base").sort(KEY)
        allrows.append(j.with_columns(pl.lit(f"{base}+{f}@{k}").alias("cand")))
        print(f"\n=== {base}+{f}@{k} vs {base}: 12 conditions ===")
        print(j.select(*KEY, *[pl.col(x) for x in ("cagr", "cagr_base", "dd", "dd_base", "calmar", "calmar_base", "sharpe", "sharpe_base", "P0", "P0_base", "DEV", "DEV_base",
                                                 "REP", "REP_base", "REP_dd", "REP_dd_base", "worst_m", "worst_m_base", "cuts")]))
        print("median:", {x: round(float(j[x].median()), 4) for x in ("cagr", "cagr_base", "dd", "dd_base", "calmar", "calmar_base", "sharpe", "sharpe_base")})
    pl.concat(allrows).write_csv(OUT / "headtohead_12.csv")

    # A4 赢家 vs A5（README 基准 + 12 条件）
    fa, ka = SEL["A4"]
    c = p.filter((pl.col("b") == "A4") & (pl.col("label") == f"A4+{fa}") & (pl.col("k") == ka)).select(*KEY, *COLS)
    r = p.filter((pl.col("b") == "A") & (pl.col("label") == "A+iwm_fri2") & (pl.col("k") == 0.94)).select(*KEY, *COLS)
    j = c.join(r, on=KEY, suffix="_A5").sort(KEY)
    print(f"\n=== A4+{fa}@{ka} vs A5: 12 conditions ===")
    print(j.select(*KEY, *[pl.col(x) for x in ("cagr", "cagr_A5", "dd", "dd_A5", "calmar", "calmar_A5", "sharpe", "sharpe_A5", "REP", "REP_A5", "REP_dd", "REP_dd_A5", "cuts", "cuts_A5")]))
    j.write_csv(OUT / "headtohead_A4win_vs_A5.csv")

    # 邻域
    items = {}
    for tag, (base, f, k) in cfg.items():
        w, d = cand(base, f, k)
        items[f"{base}+{f}@{k}"] = (w, d, capsd[base])
        w0 = base_w(base); d0 = {n: stream_def(n) for n in w0}
        items[base] = (w0, d0, capsd[base])
    w, d = cand("A", "iwm_fri2", 0.94)
    items["A5"] = (w, d, capsd["A"])
    jobs = [(n, w, d, cp, cap) for n, (w, d, cp) in items.items() for cap in (25_000, 1_000_000)]
    with Pool(8) as pool:
        res = pool.map(nb, jobs)
    rows = []
    for label, cap, o in res:
        a = lambda key: np.array([m[key] for m in o[1:]])  # noqa: E731
        rows.append(dict(cfg=label, capital=cap, pt_cagr=o[0]["cagr"], pt_dd=o[0]["dd"], nb_cagr_med=np.median(a("cagr")), nb_dd_med=np.median(a("dd")),
                         nb_dd_p10=np.quantile(a("dd"), .1), nb_calmar_med=np.median(a("calmar")), nb_calmar_p10=np.quantile(a("calmar"), .1), nb_REP_med=np.median(a("REP"))))
    n = pl.DataFrame(rows).sort("capital", "cfg")
    n.write_csv(OUT / "neighbourhood.csv")
    print("\n=== neighbourhood (40 draws, slip 0.5, readme; caps = base's own fine caps x draw factor) ==="); print(n)
    # 配对：同一 draw 候选 vs 底
    byk = {(l, c): o for l, c, o in res}
    for tag, (base, f, k) in cfg.items():
        for cap in (25_000, 1_000_000):
            x, y = byk[(f"{base}+{f}@{k}", cap)][1:], byk[(base, cap)][1:]
            print(f"paired {base}+{f}@{k} vs {base} ${cap}: cagr+ {np.mean([a['cagr'] > b['cagr'] for a, b in zip(x, y)]):.0%}  dd shallower {np.mean([a['dd'] >= b['dd'] - 1e-12 for a, b in zip(x, y)]):.0%}  dual {np.mean([(a['cagr'] > b['cagr']) and (a['dd'] >= b['dd'] - 1e-12) for a, b in zip(x, y)]):.0%}  calmar+ {np.mean([a['calmar'] > b['calmar'] for a, b in zip(x, y)]):.0%}")

    # 尾部
    def worst(lab, k, wd, b):
        d = p.filter((pl.col("b") == b) & (pl.col("label") == lab) & (pl.col("k") == k))
        return -np.array([json.loads(x) for x in d[f"bw{wd}"]]).min(axis=0), d
    print("\n=== tail: worst book (max over 12 cond, % equity) vs cap; excess = max over 34 fine scen of (worst - cap) ===")
    trows = []
    for tag, (base, f, k) in cfg.items():
        for lab, kk in ((f"{base}+{f}", k), (base, 1.0)):
            for wd in WDS:
                W, _ = worst(lab, kk, wd, base)
                cap = np.array(capsd[base][wd])
                trows.append(dict(cfg=f"{lab}@{kk}", base=base, wd=wd, max_excess_fine=float((W[:34] - cap).max()), n_viol=int((W[:34] > cap + 1e-9).sum()),
                                  **{f"h{i}": float(W[34 + i]) for i in range(5)}, **{f"d{int(s*100)}": float(W[fs.index((s, s))]) for s in (0.08, 0.12)}))
    # A4 赢家 vs A5 远尾
    for lab, kk, b in ((f"A4+{fa}", ka, "A4"), ("A+iwm_fri2", 0.94, "A")):
        for wd in WDS:
            W, _ = worst(lab, kk, wd, b)
            trows.append(dict(cfg=f"{lab}@{kk}[cmp]", base=b, wd=wd, max_excess_fine=float("nan"), n_viol=-1, **{f"h{i}": float(W[34 + i]) for i in range(5)},
                              **{f"d{int(s*100)}": float(W[fs.index((s, s))]) for s in (0.08, 0.12)}))
    T = pl.DataFrame(trows)
    T.write_csv(OUT / "tail_check.csv")
    print(T)
    print("HIST5 (IWM,SPY drop):", HIST5)
    # A4 赢家 vs A5：README 25k slip0.5 的远尾（单条件）
    for lab, kk, b in ((f"A4+{fa}", ka, "A4"), ("A+iwm_fri2", 0.94, "A"), ("A4", 1.0, "A4"), ("A", 1.0, "A")):
        d = p.filter((pl.col("b") == b) & (pl.col("label") == lab) & (pl.col("k") == kk) & (pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
        for wd in WDS:
            W = -np.array(json.loads(d[f"bw{wd}"][0]))
            print(f"readme/25k/0.5 {lab}@{kk} wd{wd}: same-drop 8% {W[fs.index((0.08, 0.08))]:.1%}  12% {W[fs.index((0.12, 0.12))]:.1%}")


if __name__ == "__main__":
    main()
