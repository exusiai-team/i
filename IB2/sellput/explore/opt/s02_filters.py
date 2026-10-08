"""S02：S01 入围结构 × 入场过滤（真实 VIX 期限结构/趋势/VRP）× 出场（含标的破位止损）。

用法：python s02_filters.py [workers] [top_n]
入围：S01 里 IS ratio 排名靠前、且每个 (side, dte) 至少取一个，避免只剩一个簇。
"""
from __future__ import annotations

import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import polars as pl

from books import book, safe_workers
from s01_verticals import SYM
from signals import spx_signals
from strat import IS_END, OOS_START, build, daily_pnl, metrics

OUT = Path(__file__).resolve().parent / "out"
FILTERS = {
    "none": lambda s: True,
    "ts<1": lambda s: s["ts"] < 1.0,
    "ts<1.05": lambda s: s["ts"] < 1.05,
    "ts<0.95": lambda s: s["ts"] < 0.95,
    "ma200": lambda s: s["ma200"] > 0,
    "ts<1&ma200": lambda s: s["ts"] < 1.0 and s["ma200"] > 0,
    "vix<25": lambda s: s["vix"] < 25,
    "vix>14": lambda s: s["vix"] > 14,
    "vrp>0": lambda s: s["vrp"] > 0,
    "ts9<1": lambda s: s["ts9"] < 1.0,
    "ret1<0": lambda s: s["ret1"] < 0,
    "ret1>0": lambda s: s["ret1"] > 0,
}
_B = _SIG = None


def _init():
    global _B, _SIG
    _B = book(SYM, 60)
    sig = spx_signals()
    _SIG = {r["date"]: r for r in sig.iter_rows(named=True)}


def parse(name):
    side, dte, delta, width, ex = name.split("|")
    return side, int(dte), float(delta), float(width), ex


DTE_WIN = {1: (1, 1), 2: (2, 2), 4: (3, 5), 7: (6, 8), 14: (12, 16), 21: (18, 24), 30: (27, 33), 45: (40, 50)}
EXIT_RULES = {"hold": {}, "tp50": {"tp": 0.5}, "tp75": {"tp": 0.75}, "tp50sl2": {"tp": 0.5, "sl": 2.0},
              "sl1": {"sl": 1.0}, "tp50t": {"tp": 0.5, "exit_dte": 7}}


def run_one(name):
    side, dte, delta, width, ex = parse(name)
    lo, hi = DTE_WIN[dte]
    spec = {"dte": dte, "lo": lo, "hi": hi}
    if side in ("put", "ic"):
        spec["put"] = (delta, width)
    if side in ("call", "ic"):
        spec["call"] = (delta, width)
    b, cal = _B, _B.dates
    pairs = []
    for t in cal:
        legs = build(b, t, spec)
        tr = b.open(t, legs) if legs else None
        if tr is None:
            continue
        P = b.path(tr)
        if P["dates"]:
            pairs.append((tr, P))
    rows = []
    rule = EXIT_RULES[ex]
    shorts = {id(tr): [lg for lg in tr.legs if lg.qty < 0] for tr, _ in pairs}

    def breach(tr, buf):
        ks = shorts[id(tr)]
        kp = max((lg.strike for lg in ks if lg.right == "P"), default=None)
        kc = min((lg.strike for lg in ks if lg.right == "C"), default=None)

        def f(k, P):
            S = b.settle.get(P["dates"][k])
            if S is None:
                return False
            return (kp is not None and S < kp * (1 + buf)) or (kc is not None and S > kc * (1 - buf))
        return f
    def regime(th):
        """持仓期间某日收盘 VIX/VIX3M > th → 当天收盘平掉（入场过滤管不到已开的仓）。"""
        def f(k, P):
            s = _SIG.get(P["dates"][k])
            return s is not None and s["ts"] is not None and s["ts"] > th
        return lambda tr: f

    stops = {"": None, "brk0": lambda tr: breach(tr, 0.0), "brk1": lambda tr: breach(tr, 0.01),
             "ts>1": regime(1.0), "ts>1.05": regime(1.05), "ts>0.95": regime(0.95)}
    for fname, f in FILTERS.items():
        sel = [(tr, P) for tr, P in pairs if tr.t0 in _SIG and f(_SIG[tr.t0])]
        if len(sel) < 30:
            continue
        for sname, mk in stops.items():
            trades = [b.realize(tr, P, **rule, exit_on=None if mk is None else mk(tr)) for tr, P in sel]
            pnl, risk = daily_pnl(trades, cal)
            row = {"name": name, "filter": fname, "stop": sname, "n": len(trades),
                   "win": float(np.mean([t.total > 0 for t in trades]))}
            for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
                row.update({f"{tag}_{k}": v for k, v in metrics(pnl, risk, cal, a, z).items()})
            rows.append(row)
    return rows


def shortlist(top_n):
    s = pl.read_parquet(OUT / "s01.parquet").filter(pl.col("n") > 200)
    best = s.sort("is_ratio", descending=True).head(top_n)["name"].to_list()
    per_bucket = (s.sort("is_ratio", descending=True).group_by("side", "dte", maintain_order=True).head(2)["name"].to_list())
    return list(dict.fromkeys(best + per_bucket))


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else safe_workers(3.5)
    top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    names = shortlist(top_n)
    print(len(names), "configs", flush=True)
    t0, out = time.time(), []
    with Pool(workers, initializer=_init) as pool:
        for i, rows in enumerate(pool.imap_unordered(run_one, names)):
            out += rows
            print(f"{i + 1}/{len(names)} {time.time() - t0:.0f}s", flush=True)
    pl.DataFrame(out).write_parquet(OUT / "s02.parquet")
    print("done")


if __name__ == "__main__":
    main()
