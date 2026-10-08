"""烟雾测试：复现 FINAL old / U，并计时。"""
import time
from u2_common import *
t0 = time.time()
for u in (False, True):
    for b in ("local", "nb"):
        for k, per in PERS[b].items():
            t1 = time.time()
            _, eq, acct, m = bt(F, SP.FINAL_VRP, per, False, u, b)
            print(u, b, k, f"cagr={m['cagr']:.4f} dd={m['max_dd']:.4f} sh={m['sharpe']:.3f} n={m['trades']} t={time.time()-t1:.1f}s")
print("total", time.time() - t0)
