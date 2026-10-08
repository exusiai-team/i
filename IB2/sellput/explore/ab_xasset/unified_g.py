"""U 口径下把"周一→周二 × 0.25"加到 B4X / B4L 上（B4XG、B4LG），与 B4G、B4、B4X 同条件对照。输出 out/unified_g.csv。"""
from __future__ import annotations

from multiprocessing import Pool

import polars as pl

import common as C
import r3_gapaware as R3
import transfer as TR
import unified as U

V = {"B4XG": ("B4X", 0.25), "B4LG": ("B4L", 0.25), "B4G": ("B4", 0.25), "B4": ("B4", 1.0), "B4X": ("B4X", 1.0)}


def one(a):
    lab, (slip, cap) = a
    T, m = V[lab]
    S = TR._lib().S
    w = {n: rf * (m if n in R3.MON_TUE else 1.0) for n, rf in S.TIERS[T].items()}
    eq, _, _ = U.run(w, S.tail_scen(T), S.TAIL_CAP.get(T), slip, cap)
    return dict(tier=lab, slip=slip, capital=cap, **TR._lib().metrics(eq))


def main():
    with Pool(14) as p:
        rows = p.map(one, [(lab, c) for lab in V for c in U.CONDS])
    d = pl.DataFrame(rows)
    d.write_csv(C.OUT / "unified_g.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(250)
    print(d.select("tier", "slip", "capital", *[pl.col(c).round(4) for c in ("cagr", "dd", "calmar", "sharpe", "REP", "worst_m")])
          .sort("tier", "slip", "capital"))


if __name__ == "__main__":
    main()
