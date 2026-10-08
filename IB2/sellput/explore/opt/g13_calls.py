"""G13：call 价差逐笔路径面板（与 g01 put 面板同格式），为"call 侧 / 铁鹰"研究准备，只用真实 EOD 盘口。

一笔 = strat.build 选出的卖 call 价差（卖 |Δ| 的 call，买 短腿 + 宽度×F 的 call），记录开仓到到期前每个收盘：
  m = Σqty·mid×100，h = Σ|qty|·半价差×100，dS = 短腿 |Δ|，iv = 短腿 IV，F = 隐含远期，tl = 剩余交易日。
到期按结算价内在价值。同一天、同到期的 put 面板（g01）与本面板相加就是铁鹰：m、h、final 相加，
最大亏损 = max(put 宽, call 宽)×100 + 两边开仓现金流（到期时只可能一边亏）。
输出 out/g13_<SYM>.pkl。用法：python g13_calls.py SYM
"""
from __future__ import annotations

import pickle
import sys
import time
from multiprocessing import Pool

import numpy as np

import g01_paths as g01
from books import book, safe_workers
from strat import build
from strategy import normal_gap

GRID = dict(H=[1, 2, 3, 5], D=[0.10, 0.15, 0.20, 0.25, 0.30], W=[0.01, 0.02, 0.04, 0.08])


def one(b, t, spec):
    legs = build(b, t, spec)
    if not legs:
        return None
    day = b.by_date[t]
    rows = []
    for lg in legs:
        r = day.filter((day["expiration"] == lg.exp) & (day["right"] == lg.right) & (day["strike"] == lg.strike))
        if r.is_empty():
            return None
        rows.append(r.row(0, named=True))
    q = np.array([lg.qty for lg in legs], float)
    E = legs[0].exp
    ser = [b.series(lg) for lg in legs]
    last = rows
    m, h, dS, iv, F, dates = [], [], [], [], [], []
    for i in range(b.di[t], len(b.dates)):
        d = b.dates[i]
        if d >= E:
            break
        last = [s.get(d, r) for s, r in zip(ser, last)]
        mid = np.array([r["mid"] for r in last], float)
        hs = np.array([(r["ask"] - r["bid"]) / 2 for r in last], float)
        m.append(float(q @ mid) * 100)
        h.append(float(np.abs(q) @ hs) * 100)
        dS.append(abs(float(last[0]["delta"])))
        iv.append(float(last[0]["iv"]))
        F.append(float(last[0]["F"]))
        dates.append(d)
    S = b.settle.get(E)
    if not dates or S is None or m[0] >= 0:
        return None
    final = sum(lg.qty * (max(S - lg.strike, 0) if lg.right == "C" else max(lg.strike - S, 0)) for lg in legs) * 100
    return dict(t0=t, E=E, right="C", Ks=legs[0].strike, Kl=legs[1].strike, S=S, final=final, fee=b.fee * 2,
                m=np.array(m), h=np.array(h), dS=np.array(dS), iv=np.array(iv), F=np.array(F),
                tl=np.array([spec["h"] - k for k in range(len(dates))]), dates=dates)


def run_dates(args):
    sym, idx = args
    b = g01._B
    out = []
    for i in idx:
        t = b.dates[i]
        for H in GRID["H"]:
            for dl in GRID["D"]:
                for w in GRID["W"]:
                    x = one(b, t, {"h": H, "max_gap": normal_gap(t.weekday(), H), "call": (dl, w)})
                    if x is not None:
                        x.update(sym=sym, wd=t.weekday(), H=H, delta=dl, width=w)
                        out.append(x)
    return out


def main():
    sym = sys.argv[1]
    b = book(sym, 50)
    n = len(b.dates)
    del b
    w = safe_workers(1.6, cap=8)
    chunks = [(sym, list(range(k, n, w * 4))) for k in range(w * 4)]
    t0, rows = time.time(), []
    with Pool(w, initializer=g01._init, initargs=(sym,)) as pool:
        for r in pool.imap_unordered(run_dates, chunks):
            rows += r
    (g01.OUT / f"g13_{sym}.pkl").write_bytes(pickle.dumps(rows))
    print(f"写出 out/g13_{sym}.pkl：{len(rows)} 笔，workers={w}，{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
