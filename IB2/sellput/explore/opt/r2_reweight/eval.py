"""R2 evaluation: B4R vs B4 (12 point conditions + 40-draw neighbourhood, IS vs REP)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r1_robust"))
OUT = Path(__file__).resolve().parent / "out"


def main():
    import numpy as np
    import pandas as pd

    from lib import Gates, S, tier_defs
    from robust import draws, eval_point

    defs, w4 = tier_defs("B4")
    w4r = json.loads((OUT / "b4r_weights.json").read_text())["B4R"]
    caps, scen = S.TAIL_CAP["B4"], S.tail_scen("B4")
    keys = ["cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd"]

    rows = []
    for basis in ("readme", "patched"):
        for slip in (0.5, 1.0):
            for cap in (25_000, 100_000, 1_000_000):
                r = dict(basis=basis, slip=slip, capital=cap)
                for lab, w in (("B4", w4), ("B4R", w4r)):
                    m = eval_point(defs, w, slip, cap, Gates(basis=basis), scen, caps)
                    for k in keys:
                        r[f"{lab}_{k}"] = m[k]
                r["cagr_hi"] = r["B4R_cagr"] > r["B4_cagr"]
                r["dd_better"] = r["B4R_dd"] > r["B4_dd"]
                r["both"] = r["cagr_hi"] and r["dd_better"]
                r["calmar_hi"] = r["B4R_calmar"] > r["B4_calmar"]
                rows.append(r)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "point12.csv", index=False)

    nb_rows, jrows = [], []
    for cap in (25_000, 1_000_000):
        for lab, w in (("B4", w4), ("B4R", w4r)):
            ms = [eval_point(defs, wi, 0.5, cap, Gates(), scen, caps, k) for wi, k in draws(w, 41)[1:]]
            a = lambda k: np.array([m[k] for m in ms])  # noqa: E731
            is_c, rep_c = a("IS") / -a("IS_dd"), a("REP") / -a("REP_dd")
            nb_rows.append(dict(capital=cap, tier=lab, n=len(ms),
                                calmar_med=np.median(a("calmar")), calmar_p10=np.quantile(a("calmar"), .1),
                                dd_med=np.median(a("dd")), dd_p10=np.quantile(a("dd"), .1),
                                cagr_med=np.median(a("cagr")), REP_med=np.median(a("REP")),
                                REPcalmar_med=np.median(rep_c), IScalmar_med=np.median(is_c),
                                REPdd_med=np.median(a("REP_dd"))))
    nb = pd.DataFrame(nb_rows)
    nb.to_csv(OUT / "neighbourhood.csv", index=False)
    J = {}
    for lab in ("B4", "B4R"):
        for f in ("IScalmar_med", "REPcalmar_med"):
            J[(lab, f)] = nb[nb.tier == lab][f].mean()
    pd.set_option("display.width", 250, "display.max_columns", 50)
    with open(OUT / "summary.txt", "w") as fh:
        def P(s=""):
            print(s)
            fh.write(s + "\n")
        P("== 12 conditions: point ==")
        P(df[["basis", "slip", "capital"] + [f"{p}_{k}" for k in ("cagr", "dd", "calmar") for p in ("B4", "B4R")]
             + ["REP_dd" if False else "B4_REP_dd", "B4R_REP_dd", "cagr_hi", "dd_better", "both", "calmar_hi"]].round(4).to_string())
        P(df[["basis", "slip", "capital", "B4_sharpe", "B4R_sharpe", "B4_P0", "B4R_P0", "B4_DEV", "B4R_DEV", "B4_REP", "B4R_REP"]].round(4).to_string())
        P(f"CAGR higher {df.cagr_hi.sum()}/12, DD shallower {df.dd_better.sum()}/12, both {df.both.sum()}/12, Calmar higher {df.calmar_hi.sum()}/12")
        P("\n== neighbourhood (40 draws, slip 0.5) ==")
        P(nb.round(4).to_string())
        P("\nJ (mean over $25k/$1M of median per-draw Calmar)")
        for lab in ("B4", "B4R"):
            P(f"{lab}: J_IS={J[(lab,'IScalmar_med')]:.4f}  J_REP={J[(lab,'REPcalmar_med')]:.4f}")
        P(f"J_IS change {J[('B4R','IScalmar_med')]/J[('B4','IScalmar_med')]-1:+.2%}; J_REP change {J[('B4R','REPcalmar_med')]/J[('B4','REPcalmar_med')]-1:+.2%}")


if __name__ == "__main__":
    main()
