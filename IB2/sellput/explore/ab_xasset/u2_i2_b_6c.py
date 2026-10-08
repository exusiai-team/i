"""6c：C × 1.24（不设尾部预算）能否在唯一口径 U 下替代 B4 / B4G / B4XG？（旧：feedback.py F2 / R2 r2_tiers，README 口径 4/12 双优，被否）

方法：候选 = 事先写死的两个
  C124   = strategy.TIERS["C"] 全部 × 1.24，无尾部预算；
  C124G  = 同上且 iwm_mon1_w4 × 0.25（周一→周二降到 1/4，即 C80G × 1.55）。
对 B4、B4G、B4XG（及信息用的 C80G）各比一次：$25k / slip 0.5 的 CAGR / 回撤 / Calmar，6 个条件双优个数，
ΔCAGR / ΔDD 中位，对参照"权重 + 上限同乘 k'"的纯杠杆前沿的回撤优势。
预注册判定：对参照双优 ≥ 5/6 且前沿优势 6/6 为正才算通过（见 u2_i2_bcommon.passes）。
输出 out/u2_i2_b6c.csv、out/u2_i2_b6c.log。
"""
from __future__ import annotations

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X

REFS = {"B4": "B4", "B4G": "B4G", "B4XG": "B4XG", "C80G": "C80G"}


def main():
    cw = dict(X.S().TIERS["C"])
    cands = {"C124": {n: v * 1.24 for n, v in cw.items()},
             "C124G": {n: v * 1.24 * (0.25 if n in B.MON_TUE else 1.0) for n, v in cw.items()}}
    fh = open(C.OUT / "u2_i2_b6c.log", "w", encoding="utf-8")
    csv = []
    for lab, w in cands.items():
        rows = X.run6(lambda s, c: X.run(w, (), None, s, c)[0])
        B.head(lab, rows)
        B.report(lab, rows, REFS, fh, csv)
    B.write_csv(csv, C.OUT / "u2_i2_b6c.csv")


if __name__ == "__main__":
    main()
