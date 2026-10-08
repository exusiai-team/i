"""5d：B4 底仓倍数在 iwm_fri2 在场时重调（旧：opt/r2_b4k，B2 × m + iwm_fri2，m 1.00–1.30，每个 m 对 B4 都是 0/12，1.14 不变）——U 口径重测。

方法（事先写死）
  家族 B4m   ：strategy.TIERS["B2"] × m + iwm_fri2 0.10（排最后），B4 的尾部情景与上限（TAIL_CAP["B4"]）；
  家族 B4Gm ：同上，但 iwm_mon1 / iwm_mon1_w4 × 0.25（G 版）。
  m ∈ {1.00, 1.02, …, 1.30}（16 个）。m = 1.14 的 B4m = B4、B4Gm = B4G（核对用）。
  参照：B4m 对 B4（旧参照）与 B4G（当前默认）；B4Gm 对 B4G 与 B4。前沿 = 参照档位权重与上限同乘 k' 的纯杠杆线。
预注册判定：对参照双优 ≥ 5/6 且前沿优势 6/6 为正；另报 6 条件中位 Calmar（u_kcheck 的口径）。
输出 out/u2_i2_b5d.csv、out/u2_i2_b5d.log。
"""
from __future__ import annotations

import numpy as np

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X

MS = [round(1.00 + 0.02 * i, 2) for i in range(16)]


def main():
    S = X.S()
    scen, caps = S.tail_scen("B4"), S.TAIL_CAP["B4"]
    fh = open(C.OUT / "u2_i2_b5d.log", "w", encoding="utf-8")
    csv = []
    for fam, g in (("B4m", 1.0), ("B4Gm", 0.25)):
        refs = {"B4": "B4", "B4G": "B4G"}
        for m in MS:
            w = {n: v * m * (g if n in B.MON_TUE else 1.0) for n, v in S.TIERS["B2"].items()}
            w["iwm_fri2"] = 0.10
            rows = X.run6(lambda s, c: X.run(w, scen, caps, s, c)[0])
            j = B.report(f"{fam}(m={m:.2f})", rows, refs, fh, csv)
            med_cal = float(np.median([r["calmar"] for r in rows]))
            msg = f"   6条件中位Calmar {med_cal:.2f}"
            print(msg, flush=True)
            fh.write(msg + "\n")
    B.write_csv(csv, C.OUT / "u2_i2_b5d.csv")


if __name__ == "__main__":
    main()
