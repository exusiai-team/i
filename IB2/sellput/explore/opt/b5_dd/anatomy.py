"""B4 回撤归因（README 口径 $25k slip 0.5）：前 5 段回撤（峰→谷），每段各流贡献（占峰值权益 pp）与最差单日。"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402

off = gl.Offline()
S._FOMC = frozenset(S._FOMC - {gl.FOMC_PATCH})
off.tier = S.TIERS["B4"]
cal = off.calendar()
sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
tr = off.flatten(off.load_streams(0.5))
eq, done, _ = tail.portfolio_tail(tr, cal, 0.1, 25000, spot, sym, S.TAIL_SCEN, S.TAIL_CAP["B4"])
v = eq["equity"].to_numpy()
dates = eq["date"].to_list()
# 每日各流损益
pnl = defaultdict(lambda: defaultdict(float))
for x, u in done:
    for d, p in zip(x.dates, x.pnl):
        pnl[d][x.info["stream"]] += u * p
peak = np.maximum.accumulate(v)
dd = v / peak - 1
eps, i = [], 0
while i < len(v):
    if dd[i] < 0:
        j = i
        while j < len(v) and dd[j] < 0:
            j += 1
        k = i + int(np.argmin(dd[i:j]))
        pk = i - 1
        eps.append((dd[k], pk, k))
        i = j
    else:
        i += 1
eps.sort()
for depth, pk, k in eps[:6]:
    contrib = defaultdict(float)
    for d in dates[pk + 1:k + 1]:
        for s, p in pnl[d].items():
            contrib[s] += p / v[pk] * 100
    r = v[pk + 1:k + 1] / v[pk:k] - 1
    wd = int(np.argmin(r))
    print(f"{dates[pk]}→{dates[k]} depth {depth*100:.1f}% days {k-pk} | worst day {dates[pk+1+wd]} {r[wd]*100:.1f}% |",
          ", ".join(f"{s} {c:+.1f}" for s, c in sorted(contrib.items(), key=lambda z: z[1])[:5]))
    iwm = spot["IWM"]
    print("   IWM moves:", [f"{d}:{(iwm[d]/iwm[dates[dates.index(d)-1]]-1)*100:+.1f}%" for d in dates[pk + 1:k + 1] if abs(iwm[d]/iwm[dates[dates.index(d)-1]]-1) > 0.015])
