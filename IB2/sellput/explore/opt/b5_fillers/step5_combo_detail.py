"""组合（事先规定：各自不劣时才测；此处两个 Monday 候选各自非被支配 12/12 但中位 ΔCAGR < +3，仍按任务要求跑组合并如实标注）
+ 非冻结权重敏感性（w=0.05，仅供参考，不参与裁决）+ 明细表。"""
import json
import numpy as np, polars as pl
import step4_eval as S
from lib import *
B4 = S.B4
C = {
    "COMBO spy_mon1_w4+iwm_fri3_w4": B4 + [("iwm_fri3_w4", 0.10), ("spy_mon1_w4", 0.10)],
    "COMBO iwm_mon3_w4+iwm_fri3_w4": B4 + [("iwm_fri3_w4", 0.10), ("iwm_mon3_w4", 0.10)],
    "COMBO spy_mon1_w4+iwm_mon3_w4": B4 + [("spy_mon1_w4", 0.10), ("iwm_mon3_w4", 0.10)],
    "SENS(w=0.05,非冻结) spy_mon1_w4": B4 + [("spy_mon1_w4", 0.05)],
    "SENS(w=0.05,非冻结) iwm_mon3_w4": B4 + [("iwm_mon3_w4", 0.05)],
}
rows = S.evaluate(C)
pl.DataFrame(rows).write_csv(OUT / "rows_combo.csv")
s = S.summ(rows); s.write_csv(OUT / "summary_combo.csv")
pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(20); pl.Config.set_tbl_rows(80)
print(s)
allr = pl.read_csv(OUT / "rows.csv")
pl.Config.set_fmt_str_lengths(40)
for n in ("spy_mon1_w4", "iwm_mon3_w4", "iwm_fri3_w4", "spy_fri2_w4", "iwm_fri2_exitMon(replace)", "iwm_thu2_w4", "spy_mon2"):
    g = allr.filter(pl.col("name") == n)
    print("\n", n)
    print(g.select("basis", "slip", "cap", (pl.col("cagr")*100).round(1), (pl.col("dd")*100).round(2), (pl.col("d_cagr")*100).round(2), (pl.col("d_dd")*100).round(2), (pl.col("d_REP")*100).round(1), "dual", "dominated", "cut", "cut_b4", "fills", "cap_ok"))
print("\nTHU tail B4 vs thu2 (25k readme 0.5)")
g = allr.filter((pl.col("name") == "iwm_thu2_w4"))
for r in g.iter_rows(named=True):
    print(r["basis"], r["slip"], r["cap"], "thu worst min", round(r["worst_thu"]*100,1), "B4", round(r["worst_thu_b4"]*100,1), "fri", round(r["worst_fri"]*100,1), "mon", round(r["worst_mon"]*100,1))
print(json.loads(g.filter((pl.col("basis")=="readme")&(pl.col("slip")==0.5)&(pl.col("cap")==25000))["thu_all"][0]))
print(json.loads(g.filter((pl.col("basis")=="readme")&(pl.col("slip")==0.5)&(pl.col("cap")==25000))["thu_all_b4"][0]))
print("fri/mon cap:", strategy.TAIL_CAP["B4"][4], strategy.TAIL_CAP["B4"][0])
