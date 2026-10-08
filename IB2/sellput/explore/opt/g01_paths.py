"""G01：按星期几的 put 价差逐笔"路径面板"——为开平仓门槛研究准备，只用真实 EOD 盘口。

一笔 = strat.build 选出的价差（和 strategy.py / plan.py 同一套选腿），记录开仓到到期前每个收盘的状态：
  m    两腿 Σqty·mid ×100（盯市）         h    两腿 Σ|qty|·半价差 ×100（平仓滑点 = slip × h）
  dS   短腿 |Δ|                        iv   短腿 IV            F   隐含远期
  tl   离到期还剩几个交易日（到期日 = 0）
到期按结算价内在价值（无佣金、无滑点，与 bt.Book.path 相同）。开仓现金流 cost0(s) = m0 + s·h0（s = slip）。
这样任意平仓规则、任意 slip 都能离线重放，不用再跑 Book。
输出 out/g01_<SYM>.pkl：list[dict]。
用法：python g01_paths.py SYM
"""
from __future__ import annotations

import pickle
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from books import book, safe_workers
from strat import build
from strategy import normal_gap

OUT = Path(__file__).resolve().parent / "out"
GRID = {
    "IWM": dict(H=[1, 2, 3, 4, 5, 6, 8, 10], D=[0.15, 0.20, 0.25, 0.30, 0.40], W=[0.01, 0.02, 0.04, 0.08]),
    "SPY": dict(H=[1, 2, 3, 4, 5, 6, 8, 10], D=[0.15, 0.20, 0.30, 0.40], W=[0.01, 0.02, 0.04, 0.08]),
    "QQQ": dict(H=[1, 2, 3], D=[0.15, 0.20, 0.25, 0.30], W=[0.02, 0.04, 0.08]),   # 迁移检验（g18），数据到 2026-04
    # 与美股大盘相关性较低的 ETF：只有周五到期，周末那段靠"周五开、周一收盘平"或持有到下周五（g15）
    **{s: dict(H=[1, 2, 3, 4, 5], D=[0.15, 0.20, 0.30], W=[0.02, 0.04, 0.08]) for s in ("EEM", "SLV", "XLE", "GLD", "TLT")},
}
_B = None


def _f(x) -> float:
    """盘口缺 Δ / IV / 远期时记 nan（EEM 等流动性差的链会有）。"""
    return float("nan") if x is None else float(x)


def _init(sym):
    global _B
    _B = book(sym, 50)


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
        dS.append(abs(_f(last[0]["delta"])))
        iv.append(_f(last[0]["iv"]))
        F.append(_f(last[0]["F"]))
        dates.append(d)
    S = b.settle.get(E)
    if not dates or S is None or m[0] >= 0:
        return None
    final = sum(lg.qty * max(lg.strike - S, 0) for lg in legs) * 100
    tl = [spec["h"] - k for k in range(len(dates))]
    return dict(t0=t, E=E, Ks=legs[0].strike, Kl=legs[1].strike, S=S, final=final, fee=b.fee * 2,
                m=np.array(m), h=np.array(h), dS=np.array(dS), iv=np.array(iv), F=np.array(F), tl=np.array(tl),
                dates=dates)


def run_dates(args):
    sym, idx = args
    b, g = _B, GRID[sym]
    out = []
    for i in idx:
        t = b.dates[i]
        for H in g["H"]:
            for dl in g["D"]:
                for w in g["W"]:
                    spec = {"h": H, "max_gap": normal_gap(t.weekday(), H), "put": (dl, w)}
                    x = one(b, t, spec)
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
    with Pool(w, initializer=_init, initargs=(sym,)) as pool:
        for r in pool.imap_unordered(run_dates, chunks):
            rows += r
            print(f"{len(rows)} 笔，{time.time() - t0:.0f}s", flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / f"g01_{sym}.pkl").write_bytes(pickle.dumps(rows))
    print(f"写出 out/g01_{sym}.pkl：{len(rows)} 笔，workers={w}，{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
