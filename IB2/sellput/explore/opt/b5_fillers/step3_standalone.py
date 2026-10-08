"""新流独立统计（每单位风险 = pnl 之和 / 最大亏损；IS <= 2025-09-24，REP 之后）+ 日 P&L/风险 相关性。"""
import bisect, json
import numpy as np
from lib import *
env = Env5()
cal = env.cal; ci = {d: i for i, d in enumerate(cal)}
def daily(trs):
    a = np.zeros(len(cal))
    for x in trs:
        for d, p in zip(x.dates, x.pnl):
            j = ci.get(d)
            if j is None:
                j = bisect.bisect_left(cal, d)
                if j >= len(cal): continue
            a[j] += p / x.risk
    return a
def stat(trs):
    r = np.array([x.pnl.sum() / x.risk for x in trs]); isv = np.array([x.t0 <= IS_END for x in trs])
    f = lambda m: (int(m.sum()), float(r[m].mean()) if m.any() else float("nan"), float((r[m] < 0).mean()) if m.any() else float("nan"), float(r[m].min()) if m.any() else float("nan"))
    return dict(all=f(np.ones(len(r), bool)), IS=f(isv), REP=f(~isv))
res, series = {}, {}
for slip in (0.5, 1.0):
    for basis in ("readme", "patched"):
        by = {}
        for x in env.b3(basis, slip, 1.0): by.setdefault(x.info["stream"], []).append(x)
        for n, l in by.items():
            res[f"{n}|{basis}|{slip}"] = stat(l)
            if basis == "readme" and slip == 0.5: series[n] = daily(l)
        for n in CAND:
            l = env.new_trades(n, basis, slip)
            res[f"{n}|{basis}|{slip}"] = stat(l)
            if basis == "readme" and slip == 0.5: series[n] = daily(l)
json.dump(dict(stats=res), open(OUT / "standalone.json", "w"), indent=1)
print("stream | n(slip0.5 readme, patched) n(slip1.0 readme) | all n/mean/lossP/worst | IS n/mean/lossP/worst | REP")
for n in CAND:
    for slip in (0.5, 1.0):
        s = res[f"{n}|readme|{slip}"]; p = res[f"{n}|patched|{slip}"]
        print(f"{n:17s}{slip:4.1f} n_readme={s['all'][0]:3d} n_patched={p['all'][0]:3d} | " + " | ".join(f"{v[0]:3d} {v[1]:+.3f} {v[2]:.2f} {v[3]:+.2f}" for v in (s['all'], s['IS'], s['REP'])))
old = [n for n in series if n not in CAND]
print("\ncorr daily pnl/risk (readme slip0.5) with existing B3 streams and iwm_fri2")
print(f"{'':17s}" + "".join(f"{m[:10]:>11s}" for m in old + ["iwm_fri2"]))
for n in CAND:
    if n == "iwm_fri2": continue
    print(f"{n:17s}" + "".join(f"{np.corrcoef(series[n], series[m])[0,1]:11.2f}" for m in old + ["iwm_fri2"]))
