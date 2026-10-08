"""父代理复核：B4 有上限 vs 去上限 ×1.2（README 口径 $25k / $100k，slip 0.5）的 CAGR、回撤、Calmar，
以及周五 / 周一账本在 IWM −6% / SPY −4% 与 IWM −15% / SPY −10% 下的历史最坏在场亏损。"""
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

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
X = ((0.06, 0.04), (0.15, 0.10))
for cap in (25_000, 100_000):
    for name, k, caps in (("B4", 1.0, S.TAIL_CAP["B4"]), ("B4 nocap x1.2", 1.2, None)):
        t = [replace(x, info={**x.info, "w": x.info["w"] * k}) for x in tr]
        eq, done, _ = tail.portfolio_tail(t, cal, 0.1, cap, spot, sym, S.TAIL_SCEN, caps)
        eq = eq.with_columns(pl.col("equity") / cap)
        r = off.report(eq)
        prev = dict(zip(cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
        w = {wd: tail.book_worst(done, cal, spot, sym, X, prev, weekdays={wd}) for wd in (4, 0)}
        print(f"${cap:>7} {name:14} CAGR {r['cagr']*100:6.1f}% DD {r['dd']*100:6.2f}% Calmar {r['cagr']/-r['dd']:5.2f} REP {r['REP']*100:5.0f}% "
              f"| Fri worst (−6/−4, −15/−10) {w[4][0]*100:5.0f}% {w[4][1]*100:5.0f}% | Mon {w[0][0]*100:5.0f}% {w[0][1]*100:5.0f}%")
