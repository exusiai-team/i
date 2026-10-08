"""5c：C 的结构放进 B4 的细网格尾部上限（旧：opt/r2_cstruct，CB / CB4 对 B4 0/12 双优，被否）——U 口径重测。

方法（事先写死）
  CB   = C × k，情景 / 上限 = B4L 的 34 情景细网格（TAIL_SCEN_BY_TIER["B4L"] / TAIL_CAP["B4L"]，即 B4 自己的最坏账本，未在 U 上重推）；
  CB4  = CB + iwm_fri2 0.10 排最后；
  CBG / CB4G = 上面两个再把 iwm_mon1_w4 × 0.25（G 版，对应 U 下的当前默认 B4G）。
  k ∈ {1.10, 1.12, …, 1.60}（26 个）。
  参照：B4（旧参照）与 B4G（当前默认）；前沿 = 参照权重与上限同乘 k'。
选法（事先定，同 R2）：每个家族取对参照双优个数最多、并列取前沿最小优势最大的 k；判定 = 双优 ≥ 5/6 且前沿 6/6 为正。
另：C × 1.24 不设预算见 6c。
输出 out/u2_i2_b5c.csv、out/u2_i2_b5c.log。
"""
from __future__ import annotations

import numpy as np

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X

KS = [round(1.10 + 0.02 * i, 2) for i in range(26)]


def main():
    S = X.S()
    scen, caps = S.tail_scen("B4L"), S.TAIL_CAP["B4L"]
    fh = open(C.OUT / "u2_i2_b5c.log", "w", encoding="utf-8")
    csv = []
    refs = {"B4": "B4", "B4G": "B4G"}
    for fam, f2, g in (("CB", False, 1.0), ("CB4", True, 1.0), ("CBG", False, 0.25), ("CB4G", True, 0.25)):
        for k in KS:
            w = {n: v * k * (g if n in B.MON_TUE else 1.0) for n, v in S.TIERS["C"].items()}
            if f2:
                w["iwm_fri2"] = 0.10
            rows = X.run6(lambda s, c: X.run(w, scen, caps, s, c)[0])
            B.report(f"{fam}(k={k:.2f})", rows, refs, fh, csv)
    B.write_csv(csv, C.OUT / "u2_i2_b5c.csv")
    import polars as pl
    df = pl.DataFrame(csv).with_columns(fam=pl.col("cand").str.extract(r"^(\w+)\(", 1))
    for fam in ("CB", "CB4", "CBG", "CB4G"):
        for ref in ("B4", "B4G"):
            d = df.filter((pl.col("fam") == fam) & (pl.col("ref") == ref)).with_columns(pl.col("min_gain").fill_nan(-99.0))
            b = d.sort(["dual", "min_gain"], descending=True).row(0, named=True)
            npass = d.filter((pl.col("dual") >= 5) & (pl.col("n_gain") == 6) & (pl.col("n_off") == 0)).height
            msg = (f"选法 {fam} 对 {ref}: 选 {b['cand']} $25k {b['cagr']:.1%}/{b['dd']:.1%} 双优 {b['dual']}/6 前沿正 {b['n_gain']}/{b['n_valid']} "
                   f"min {b['min_gain']:+.2f}pp ΔCAGR中位 {b['d_cagr'] * 100:+.1f}pp；过线的 k 共 {npass}/{len(KS)}")
            print(msg, flush=True)
            fh.write(msg + "\n")


if __name__ == "__main__":
    main()
