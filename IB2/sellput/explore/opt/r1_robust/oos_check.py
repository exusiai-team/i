"""R1-7：B4L 的邻域优势在样本外（REP）是否成立。B4L 按 IS（P0+DEV）邻域选出，这里把邻域拆成 IS 与 REP 分别比较。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B oos_check.py
"""
from __future__ import annotations

from multiprocessing import Pool

import numpy as np
import polars as pl


def job(a):
    import tail
    from lib import CAL, SPOT, S, metrics, tier_defs, trades
    from robust import draws, scale_caps
    tier, cap, slip = a
    d, w = tier_defs(tier)
    out = []
    for wi, k in draws(w, 80):
        tr, sym = trades(d, wi, slip)
        eq, _, _ = tail.portfolio_tail(tr, CAL, 0.1, cap, SPOT, sym, S.tail_scen(tier), scale_caps(S.TAIL_CAP[tier], k))
        m = metrics(eq.with_columns(pl.col("equity") / cap))
        out.append((m["REP"], m["REP_dd"], m["IS"], m["IS_dd"]))
    return a, np.array(out)


def main():
    from lib import OUT
    J = [(t, c, s) for t in ("B4", "B4L") for c in (25_000, 100_000, 1_000_000) for s in (0.5, 1.0)]
    with Pool(8) as p:
        R = dict(p.map(job, J))
    rows = []
    for c in (25_000, 100_000, 1_000_000):
        for s in (0.5, 1.0):
            a, b = R[("B4", c, s)][1:], R[("B4L", c, s)][1:]
            ca, cb = a[:, 0] / -a[:, 1], b[:, 0] / -b[:, 1]
            ia, ib = a[:, 2] / -a[:, 3], b[:, 2] / -b[:, 3]
            rows.append(dict(capital=c, slip=s, rep_cagr_b4=np.median(a[:, 0]), rep_cagr_l=np.median(b[:, 0]),
                             rep_dd_b4=np.median(a[:, 1]), rep_dd_l=np.median(b[:, 1]), rep_cal_b4=np.median(ca),
                             rep_cal_l=np.median(cb), rep_pair=float((cb > ca).mean()), rep_dd_pair=float((b[:, 1] > a[:, 1]).mean()),
                             is_cal_b4=np.median(ia), is_cal_l=np.median(ib), is_pair=float((ib > ia).mean())))
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "oos_check.csv")
    with pl.Config(tbl_cols=16, tbl_width_chars=230, float_precision=3):
        print(df)


if __name__ == "__main__":
    main()
