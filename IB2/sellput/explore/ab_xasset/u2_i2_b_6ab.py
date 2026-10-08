"""6a / 6b：FOMC 规则只管 h ≤ 2 的流（6a）、持有期含 CPI 的单不开（6b）——在唯一口径 U 上重测。
（旧：feedback.py F1，README 口径 B4 0/12 双优、B4L 5/12、C 7/12、A5 11/12 但只多 0.3pp，被否；CPI 规则原笔记因"只为一天加规则"被否。）

方法（事先写死）
  6a  strategy.STREAMS 里 h ≥ 3 的流（spy_fri5 / spy_thu6）不挂 FOMC 门槛（gate_by_stream），h ≤ 2 的流（含 iwm_mon2、iwm_fri2）照旧；
  6b  trade_filter：持有期 (t0, 到期日] 含 CPI 公布日（ab_xasset/cpi_dates.csv，8:30 公布，所以在场过夜才算）的单不开，所有流、含 RUTW 补位单。
  档位 B4、B4G、B4XG、C80G、A5、B4L，权重、情景、上限一律不动（上限仍是原来的数）。
  参照 = 同档位原样；另报"当前默认"（B4 / B4L → B4G，A5 → C80G，其余自己）。
预注册判定：对参照双优 ≥ 5/6 且对参照档位纯杠杆前沿的回撤优势 6/6 为正。
输出 out/u2_i2_b6ab.csv、out/u2_i2_b6ab.log。
"""
from __future__ import annotations

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X

TIERS = ("B4", "B4G", "B4XG", "C80G", "A5", "B4L")
DEFAULT = {"B4": "B4G", "B4L": "B4G", "B4G": "B4G", "B4XG": "B4XG", "C80G": "C80G", "A5": "C80G"}


def main():
    L = X.lib()
    S = X.S()
    g_nf = L.Gates(basis="patched", fomc=False)
    cpi = B.cpi_days()

    def tf(tr):
        return not any(tr.t0 < d <= tr.legs[0].exp for d in cpi)

    fh = open(C.OUT / "u2_i2_b6ab.log", "w", encoding="utf-8")
    csv = []
    for t in TIERS:
        w, sc, cp = X.tier(t)
        gb = {n: g_nf for n in w if S.STREAMS[n].h >= 3}
        refs = {"self": t, "default": DEFAULT[t]}
        rows = X.run6(lambda s, c: X.run(w, sc, cp, s, c, gate_by_stream=gb)[0])
        B.head(f"{t} 6a", rows)
        B.report(f"{t}+6a(h<=2 FOMC)", rows, refs, fh, csv)
        rows = X.run6(lambda s, c: X.run(w, sc, cp, s, c, trade_filter=tf)[0])
        B.head(f"{t} 6b", rows)
        B.report(f"{t}+6b(skip CPI)", rows, refs, fh, csv)
    B.write_csv(csv, C.OUT / "u2_i2_b6ab.csv")


if __name__ == "__main__":
    main()
