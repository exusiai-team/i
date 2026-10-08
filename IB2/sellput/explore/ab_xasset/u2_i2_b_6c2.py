"""6c 补充：6c 里唯一对参照过线的候选 C124G（C × 1.24、周一→周二 × 0.25、无预算）对 B4G 的邻域与账本尾部。
没有新候选，只对已过线的那个多看两样（旧否决的理由就是"点上好、尾部深"）：
  邻域  u2_i2_lib.nb_cal（权重 ±10% / 上限 ±5%，40 次，$25k slip 0.5）：Calmar 中位 / 10% 分位 / 回撤中位；C124G 与 B4G、C80G 并列；
  尾部  6 个条件下周一 / 周五账本在 TAIL_SCEN 11 个情景（同跌 2%…12% 等）的历史最坏在场内在价值占权益比例，与 B4 上限（B4G 的上限）比。
输出 out/u2_i2_b6c2.log。
"""
from __future__ import annotations

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X


def main():
    S = X.S()
    cw = dict(S.TIERS["C"])
    c124g = {n: v * 1.24 * (0.25 if n in B.MON_TUE else 1.0) for n, v in cw.items()}
    fh = open(C.OUT / "u2_i2_b6c2.log", "w", encoding="utf-8")

    def P(s):
        print(s, flush=True)
        fh.write(s + "\n")
        fh.flush()

    for lab, (w, sc, cp) in {"C124G": (c124g, (), None), "B4G": X.tier("B4G"), "C80G": X.tier("C80G"),
                              "B4XG": X.tier("B4XG")}.items():
        nb = X.nb_cal(w, sc, cp)
        P(f"邻域 {lab}: Calmar中位 {nb['nb_cal']:.2f} p10 {nb['nb_cal_p10']:.2f} 回撤中位 {nb['nb_dd']:.1%} 年化中位 {nb['nb_cagr']:.1%}")
    scen = S.TAIL_SCEN
    cap4 = S.TAIL_CAP["B4"]
    P("尾部情景(IWM,SPY): " + " ".join(f"{a:.3g}/{b:.3g}" for a, b in scen))
    for lab, (w, sc, cp) in {"C124G": (c124g, (), None), "B4G": X.tier("B4G")}.items():
        lw = B.ledger_worst(w, sc, cp, scen)
        for wd in (4, 0):
            P(f"账本最坏 {lab} wd{wd}: " + " ".join(f"{x:.3f}" for x in lw[wd]))
    for wd in (4, 0):
        P(f"B4 上限      wd{wd}: " + " ".join(f"{x:.3f}" for x in cap4[wd]))


if __name__ == "__main__":
    main()
