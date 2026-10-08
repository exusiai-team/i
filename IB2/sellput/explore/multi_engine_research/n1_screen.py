"""N1 筛选：周五→周一，卖 IWM put 价差（0.20Δ / 4%）+ 买同到期 QQQ / SPY put（0.20Δ / 0.30Δ）的真实 EOD 损益。
只读 opt/_enriched；每个周五（B4 周五门槛：VIX ≤ 30、VIX/VIX3M < 1、正常周末）各生成一笔。产物：out/n1_trades_<slip>.pkl
"""
from __future__ import annotations

import gc
import pickle
import sys

import numpy as np
import polars as pl

import common as C
import run_research as R

HEDGE_DELTAS = (0.20, 0.30)


def fridays(cx):
    S = cx.S
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    v3 = dict(zip(*cx.off.yf_daily("^VIX3M").select("date", "close").to_dict(as_series=False).values()))
    return [t for t in cx.cal if t.weekday() == 4 and vix.get(t, 99) <= 30 and v3.get(t) and vix[t] / v3[t] < 1]


def book(cx, sym, slip):
    sys.path.insert(0, str(C.OPT))
    from bt import COLS, Book
    q = pl.read_parquet(C.OPT / "_enriched" / f"{sym}_dte50.parquet", columns=COLS)
    d = cx.off.yf_daily(sym)
    return Book(q, dict(zip(d["date"].to_list(), d["close"].to_list())), fee=0.65, slip=slip)


def main():
    cx = R.ctx()
    sys.path.insert(0, str(C.OPT))
    import strat
    from bt import Leg
    days = fridays(cx)
    for slip in (0.5, 1.0):
        out = {}
        for sym in ("IWM", "QQQ", "SPY"):
            b = book(cx, sym, slip)
            for t in days:
                i = b.di.get(t)
                if i is None or i + 1 >= len(b.dates):
                    continue
                E = b.dates[i + 1]
                if (E - t).days != 3 or E not in b.settle:
                    continue
                if sym == "IWM":
                    legs = strat.build(b, t, {"h": 1, "max_gap": 3, "put": (0.20, 0.04)})
                    tr = b.open(t, legs) if legs else None
                    if tr is None or tr.cost0 >= 0:
                        continue
                    x = b.realize(tr, b.path(tr))
                    x.info = {"sym": sym, "kind": "short_spread", "spot": float(b.settle.get(t, np.nan))}
                    out[(t, sym, "short")] = x
                else:
                    for dl in HEDGE_DELTAS:
                        r = b.by_delta(t, E, "P", -dl)
                        if r is None:
                            continue
                        tr = b.open(t, [Leg(E, "P", r["strike"], 1)], risk="debit")
                        if tr is None:
                            continue
                        x = b.realize(tr, b.path(tr))
                        x.info = {"sym": sym, "kind": f"long_put_{dl}", "spot": float(b.settle.get(t, np.nan)), "strike": r["strike"]}
                        out[(t, sym, f"long{dl}")] = x
            del b
            gc.collect()
        (C.OUT / f"n1_trades_{slip}.pkl").write_bytes(pickle.dumps(out))
        print(slip, len(days), "fridays", len(out), "trades")


def analyze():
    import me_signals  # noqa: F401
    for slip in (0.5, 1.0):
        T = pickle.loads((C.OUT / f"n1_trades_{slip}.pkl").read_bytes())
        days = sorted({k[0] for k in T if k[1] == "IWM"})
        print(f"--- slip {slip}: {len(days)} weekends")
        for hs in ("QQQ", "SPY"):
            for dl in HEDGE_DELTAS:
                for h in (0.0, 0.25, 0.5, 1.0):
                    rets = []
                    for t in days:
                        s = T[(t, "IWM", "short")]
                        g = T.get((t, hs, f"long{dl}"))
                        if g is None:
                            continue
                        # 每 1 组 IWM 价差配 n 张对冲：名义匹配 n = h × IWM 价 / 对冲标的价
                        n = h * s.info["spot"] / g.info["spot"]
                        pnl = s.total + n * g.total
                        cap = s.risk + n * g.risk                      # 价差最大亏损 + 对冲权利金
                        rets.append(pnl / cap)
                    r = np.array(rets)
                    srt = np.sort(r)
                    print(f"{hs} {dl} h={h}: n{len(r)} mean {r.mean()*100:+.2f}% std {r.std()*100:.2f}% "
                          f"worst {srt[0]*100:+.1f}% worst3 {srt[:3].mean()*100:+.1f}% sharpe/wk {r.mean()/r.std():.3f}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "analyze":
        analyze()
    else:
        main()
        analyze()
