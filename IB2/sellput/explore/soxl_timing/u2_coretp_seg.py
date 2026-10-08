"""核心止盈 0.6 / 0.7 / 0.8：三段 Sharpe 与年化，旧口径 vs U。
问题：U 下核心止盈 0.7 的较差段 Sharpe 比旧口径掉 0.10（1.59 → 1.49），0.6 / 0.8 只掉 0.01–0.02，是哪一段、为什么。
做法：与 u2_select.py 同一套 leg_core / leg_fri_g / run_multi（整数 $25k，C + W1 r15 cap70），打印 P0 / DEV / REP 的 Sharpe、年化、回撤。
输出：stdout（重定向到 u2_coretp_seg.txt）。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_coretp_seg.py > u2_coretp_seg.txt 2>&1
"""
import u2_patch as P
from s10_frontier import *

for u in (False, True):
    P.use(u)
    print("basis", "U" if u else "old")
    for tp in (0.5, 0.6, 0.7, 0.8, None):
        r = run_multi([leg_core(0.10, 0.08, tp=tp), leg_fri_g(0.10, 0.15)], 0.7, frac=False)
        print(f"  core tp{tp}: " + " ".join(f"{k} cagr {r[f'cagr_{k}']:.3f} dd {r[f'dd_{k}']:.3f} sh {r[f'sh_{k}']:.2f} n{r[f'n_{k}']} |" for k in ("P0", "DEV", "REP")),
              f"min {r['sh_min']:.2f}", flush=True)
P.use(False)
