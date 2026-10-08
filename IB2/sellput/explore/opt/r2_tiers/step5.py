"""Step 5：邻域（权重 ±10%）、REP、尾部检查。"""
import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *

# (label, tier, k, extra, use_caps)
CFG = [("A", "A", 1.0, False, False), ("A4_1.00", "A", 1.0, True, True), ("A4_0.95", "A", 0.95, True, True),
       ("C", "C", 1.0, False, False), ("Cx0.84", "C", 0.84, False, False)]
CAPS = {t: {int(k): tuple(v) for k, v in c.items()} for t, c in json.loads((OUT / "caps.json").read_text()).items()}


def nb(args):
    import polars as pl
    from lib import CAL, SPOT, S, Gates, metrics, trades
    import tail
    from robust import draws, scale_caps
    (label, tier, k, extra, uc), cap = args
    d, w = defs_w(tier, k, extra)
    caps = CAPS[tier] if uc else None
    out = []
    for wi, ck in draws(w, 40):
        tr, sym = trades(d, wi, 0.5)
        eq, _, _ = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, S.TAIL_SCEN, scale_caps(caps, ck))
        out.append(metrics(eq.with_columns(pl.col("equity") / cap)))
    return label, cap, out


def tails(args):
    from lib import CAL, SPOT, S, Gates, run
    import tail
    (label, tier, k, extra, uc), (basis, slip, cap) = args
    d, w = defs_w(tier, k, extra)
    eq, done, cut = run(d, w, slip, cap, Gates(basis=basis), S.TAIL_SCEN, CAPS[tier] if uc else None)
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    sym = {n: S.STREAMS[n].sym for n in w}
    return label, {wd: tail.book_worst(done, CAL, SPOT, sym, S.TAIL_SCEN, prev, weekdays={wd}) for wd in WDS}


def main():
    import polars as pl
    with Pool(7) as pool:
        res = pool.map(nb, [(c, cap) for c in CFG for cap in (25_000, 1_000_000)])
        tl = pool.map(tails, [(c, cd) for c in CFG[:3] for cd in COND12])
    rows = []
    for label, cap, o in res:
        a = lambda key: np.array([m[key] for m in o[1:]])  # noqa: E731
        rows.append(dict(cfg=label, capital=cap, pt_cagr=o[0]["cagr"], pt_dd=o[0]["dd"], nb_cagr_med=np.median(a("cagr")),
                         nb_dd_med=np.median(a("dd")), nb_dd_p10=np.quantile(a("dd"), .1), nb_calmar_med=np.median(a("calmar")),
                         nb_calmar_p10=np.quantile(a("calmar"), .1), nb_REP_med=np.median(a("REP")),
                         nb_REPdd_med=np.median(a("REP_dd")), pt_REP=o[0]["REP"], pt_REP_dd=o[0]["REP_dd"]))
    n = pl.DataFrame(rows)
    n.write_csv(OUT / "neighbourhood.csv")
    pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
    print(n)
    # 尾部：每个配置每个 weekday 每个情景在 12 条件下的最坏值 vs caps_A
    trow = []
    for label in ("A", "A4_1.00", "A4_0.95"):
        ws = [t for l, t in tl if l == label]
        for wd in WDS:
            worst = [min(x[wd][j] for x in ws) for j in range(11)]
            trow.append(dict(cfg=label, wd=wd, **{f"s{j}": round(-v, 4) for j, v in enumerate(worst)}))
    for wd in WDS:
        trow.append(dict(cfg="cap_A", wd=wd, **{f"s{j}": v for j, v in enumerate(CAPS["A"][wd])}))
    T = pl.DataFrame(trow)
    T.write_csv(OUT / "tail_check.csv")
    print(T)
    for label in ("A4_1.00", "A4_0.95"):
        for wd in WDS:
            r = T.filter((pl.col("cfg") == label) & (pl.col("wd") == wd)).row(0, named=True)
            print(label, wd, "max over scen of (worst - cap):", max(r[f"s{j}"] - CAPS["A"][wd][j] for j in range(11)))


if __name__ == "__main__":
    main()
