"""S08：跨资产 ETF 期权卖方结构扫描（put 价差 / call 价差 / 铁鹰），同 S01 口径（每笔 1 美元风险，不复利）。

ETF 期权是美式、实物交割：持有到期按收盘价内在价值结算（忽略提前指派）；每张每腿 $0.65。
用法：python s08_etf.py SYM [SYM ...]   → out/s08_<SYM>.parquet / out/s08_<SYM>_pnl.npz
"""
from __future__ import annotations

import itertools
import sys
import time
from multiprocessing import Pool

import numpy as np
import polars as pl

from books import book, enriched, safe_workers, settle_prices
from strat import IS_END, OOS_START, build, daily_pnl, metrics

DTES = [(21, 18, 24), (30, 27, 34), (45, 40, 50)]
SIDES = ["put", "call", "ic"]
DELTAS = [0.05, 0.10, 0.15, 0.20, 0.30]
WIDTHS = [0.02, 0.04, 0.08]
EXITS = {"hold": {}, "tp50": {"tp": 0.5}, "tp50t7": {"tp": 0.5, "exit_dte": 7}}
MAX_DTE = 50
_B = None
_SYM = None


def check_settle(sym: str) -> dict:
    """yfinance 收盘 vs 最近到期的 parity 远期：差 >2% 的天数（拆股/数据错位的信号）。"""
    e = enriched(sym, MAX_DTE, columns=["date", "expiration", "F"]).drop_nulls("F")
    f = e.sort("expiration").group_by("date").agg(pl.col("F").first())
    s = settle_prices(sym)
    f = f.with_columns(pl.col("date").replace_strict(s, default=None).alias("yf")).drop_nulls("yf")
    bad = f.filter(((pl.col("F") / pl.col("yf")) - 1).abs() > 0.02)
    return {"days": f.height, "bad": bad.height, "med_err": float(((f["F"] / f["yf"]) - 1).abs().median())}


def _init(sym):
    global _B, _SYM
    _SYM = sym
    _B = book(sym, MAX_DTE)


def run_cfg(cfg):
    (dte, lo, hi), side, delta, width = cfg
    spec = {"dte": dte, "lo": lo, "hi": hi}
    if side in ("put", "ic"):
        spec["put"] = (delta, width)
    if side in ("call", "ic"):
        spec["call"] = (delta, width)
    b, cal = _B, _B.dates
    per = {k: [] for k in EXITS}
    for t in cal:
        legs = build(b, t, spec)
        tr = b.open(t, legs) if legs else None
        if tr is None or tr.cost0 >= 0:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        for k, rule in EXITS.items():
            if k == "tp50t7" and dte < 21:
                continue
            x = b.realize(tr, P, **rule)
            if x.exit != "open":
                per[k].append(x)
    rows, arrays = [], {}
    for k, trades in per.items():
        if len(trades) < 50:
            continue
        pnl, risk = daily_pnl(trades, cal)
        name = f"{_SYM}|{side}|{dte}|{delta}|{width}|{k}"
        arrays[name] = np.stack([pnl, risk])
        row = {"name": name, "sym": _SYM, "side": side, "dte": dte, "delta": delta, "width": width, "exit": k,
               "n": len(trades), "cr": float(np.mean([-t.cost0 / t.risk for t in trades]))}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            row.update({f"{tag}_{kk}": v for kk, v in metrics(pnl, risk, cal, a, z).items()})
        rows.append(row)
    return rows, arrays


def main():
    for sym in sys.argv[1:]:
        print(sym, "settle check", check_settle(sym), flush=True)
        cfgs = list(itertools.product(DTES, SIDES, DELTAS, WIDTHS))
        t0, allrows, allarr = time.time(), [], {}
        with Pool(safe_workers(1.5, cap=12), initializer=_init, initargs=(sym,)) as pool:
            for rows, arr in pool.imap_unordered(run_cfg, cfgs):
                allrows += rows
                allarr.update(arr)
        pl.DataFrame(allrows).write_parquet(f"out/s08_{sym}.parquet")
        np.savez_compressed(f"out/s08_{sym}_pnl.npz", **allarr)
        print(sym, "done", len(allrows), f"{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
