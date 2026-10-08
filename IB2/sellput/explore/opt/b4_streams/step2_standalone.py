"""新流独立统计 + 与 B3 现有流、B3 账本日收益的日 P&L 相关性。单位风险收益 = 每组 pnl 之和 / 最大亏损。"""
import json
import numpy as np, polars as pl
import lib
from lib import *

env = Env4()
cal = env.cal; ci = {d: i for i, d in enumerate(cal)}

def daily(trs):
    a = np.zeros(len(cal))
    for x in trs:
        for d, p in zip(x.dates, x.pnl):
            j = ci.get(d)
            if j is None:   # 日历外的日子并入下一个日历日
                import bisect
                j = bisect.bisect_left(cal, d)
                if j >= len(cal): continue
            a[j] += p / x.risk
    return a

def stat(trs):
    r = np.array([x.pnl.sum() / x.risk for x in trs]); t0 = [x.t0 for x in trs]
    isv = np.array([d <= IS_END for d in t0])
    f = lambda m: (int(m.sum()), float(r[m].mean()) if m.any() else float("nan"), float((r[m] < 0).mean()) if m.any() else float("nan"), float(r[m].min()) if m.any() else float("nan"))
    return dict(all=f(np.ones(len(r), bool)), IS=f(isv), REP=f(~isv))

res = {}; series = {}
for slip in (0.5, 1.0):
    for basis in ("readme", "patched"):
        base = env.trades(basis, slip, 1.0)
        by = {}
        for x in base: by.setdefault(x.info["stream"], []).append(x)
        for n, l in by.items():
            res[f"{n}|{basis}|{slip}"] = stat(l)
            if basis == "readme" and slip == 0.5: series[n] = daily(l)
        for n in NEW:
            l = env.new_trades(n, basis, slip, 0.1)
            res[f"{n}|{basis}|{slip}"] = stat(l)
            if basis == "readme" and slip == 0.5: series[n] = daily(l)
# B3 账本日收益
eq, done, cut = env.run("readme", 0.5, 100_000, 1.14, __import__("strategy").TAIL_CAP["B3"])
e = eq["equity"].to_numpy(); ret = np.diff(np.concatenate([[1.0], e]))/np.concatenate([[1.0], e[:-1]])
names = list(series)
corr = {n: {m: float(np.corrcoef(series[n], series[m])[0, 1]) for m in names} for n in NEW}
corr_b3 = {n: float(np.corrcoef(series[n], ret)[0, 1]) for n in NEW}
json.dump(dict(stats=res, corr=corr, corr_b3=corr_b3), open(lib.OUT / "standalone.json", "w"), indent=1)
print(f"{'stream':14s}{'slip':>5s} | all n/mean/lossP/worst | IS | REP")
for slip in (0.5, 1.0):
    for n in list(NEW) + [k for k in series if k not in NEW]:
        s = res[f"{n}|readme|{slip}"]
        print(f"{n:14s}{slip:5.1f} | " + " | ".join(f"{v[0]:3d} {v[1]:+.3f} {v[2]:.2f} {v[3]:+.2f}" for v in (s['all'], s['IS'], s['REP'])))
print("\ncorr with existing streams (daily pnl/risk, readme slip0.5):")
old = [n for n in names if n not in NEW]
print(f"{'':14s}" + "".join(f"{m[:9]:>10s}" for m in old) + "     B3book")
for n in NEW:
    print(f"{n:14s}" + "".join(f"{corr[n][m]:10.2f}" for m in old) + f"{corr_b3[n]:10.2f}")
print("\ncorr among new:")
for n in NEW: print(f"{n:14s}" + "".join(f"{corr[n][m]:8.2f}" for m in NEW))
