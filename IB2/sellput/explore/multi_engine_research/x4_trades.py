"""X4 交易生成（只读 opt/_enriched 的真实 EOD 链；不写 opt/ 的共享缓存）。

每个交易日、每个标的（IWM/SPY/QQQ）、两个结构各生成一笔 h=2 的 put 价差（strat.build 同一选腿），持有到期；
入场日筛选（M3 信号 / 对照日）在 x4_run.py 里做。产物：out/x4_trades_<SYM>_<slip>.pkl
"""
from __future__ import annotations

import gc
import pickle
import sys

import polars as pl

import common as C
import run_research as R

VARIANTS = {"X4_main": (0.30, 0.02), "X4_nb": (0.20, 0.04)}
H = 2


def build_all(cx, sym, slip):
    sys.path.insert(0, str(C.OPT))
    from bt import COLS, Book
    import strat
    import strategy as S
    q = pl.read_parquet(C.OPT / "_enriched" / f"{sym}_dte50.parquet", columns=COLS)
    d = cx.off.yf_daily(sym)
    settle = dict(zip(d["date"].to_list(), d["close"].to_list()))
    b = Book(q, settle, fee=0.65, slip=slip)
    del q
    out = []
    for t in b.dates:
        if not (C.CAL_START <= t <= C.CAL_END):
            continue
        for v, (delta, width) in VARIANTS.items():
            legs = strat.build(b, t, {"h": H, "max_gap": S.normal_gap(t.weekday(), H), "put": (delta, width)})
            tr = b.open(t, legs) if legs else None
            if tr is None or tr.cost0 >= 0:
                continue
            P = b.path(tr)
            if not P["dates"]:
                continue
            x = b.realize(tr, P)
            x.info = {"sym": sym, "variant": v}
            out.append(x)
    del b
    gc.collect()
    return out


def main():
    cx = R.ctx()
    for sym in ("IWM", "SPY", "QQQ"):
        for slip in (0.5, 1.0):
            tr = build_all(cx, sym, slip)
            p = C.OUT / f"x4_trades_{sym}_{slip}.pkl"
            p.write_bytes(pickle.dumps(tr))
            print(sym, slip, len(tr), "trades", sum(x.exit == "expiry" for x in tr), "expired")
    cx.check_hashes()


if __name__ == "__main__":
    main()
