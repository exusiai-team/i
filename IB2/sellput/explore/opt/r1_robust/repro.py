"""R1-0：面板重建的 B4 与正式交易缓存（gate_lib.Offline.load_streams）逐笔一致，并复现 b4/out/metrics.csv 的 12 个条件。

用法（在本目录）：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B repro.py
"""
from __future__ import annotations

import numpy as np
import polars as pl

from lib import CAPITALS, FOMC_PATCHED, FOMC_README, OFF, OPT, S, SLIPS, Gates, b4, metrics, tier_defs, trades


def official(basis, slip):
    S._FOMC = FOMC_PATCHED if basis == "patched" else FOMC_README
    OFF.tier = S.TIERS["B4"]
    OFF._streams_cache.pop(slip, None)
    out = OFF.flatten(OFF.load_streams(slip))
    OFF._streams_cache.pop(slip, None)
    S._FOMC = FOMC_PATCHED
    return out


def key(x):
    return (x.info["stream"], x.t0)


def main():
    defs, w = tier_defs("B4")
    bad = 0
    for basis in ("readme", "patched"):
        for slip in SLIPS:
            a = {key(x): x for x in official(basis, slip)}
            b = {key(x): x for x in trades(defs, w, slip, Gates(basis=basis))[0]}
            assert a.keys() == b.keys(), (basis, slip, len(a), len(b), sorted(a.keys() ^ b.keys())[:5])
            for k in a:
                x, y = a[k], b[k]
                same = ([(l.strike, l.qty) for l in x.legs] == [(l.strike, l.qty) for l in y.legs]
                        and x.dates == y.dates and np.allclose(x.pnl, y.pnl, atol=1e-6)
                        and abs(x.cost0 - y.cost0) < 1e-6 and abs(x.risk - y.risk) < 1e-6)
                bad += not same
            print(basis, slip, "trades", len(a), "mismatch", bad)
    assert bad == 0
    ref = pl.read_csv(OPT / "b4" / "out" / "metrics.csv").filter(pl.col("tier") == "B4")
    worst = 0.0
    for r in ref.iter_rows(named=True):
        eq, _, cut = b4(r["slip"], r["capital"], Gates(basis=r["basis"]))
        m = metrics(eq)
        d = max(abs(m["cagr"] - r["cagr"]), abs(m["dd"] - r["dd"]))
        worst = max(worst, d)
        print(r["basis"], r["slip"], r["capital"], f"{m['cagr']:.4%} vs {r['cagr']:.4%}", f"{m['dd']:.4%} vs {r['dd']:.4%}",
              "cuts", cut, r["cuts"])
    print("max |diff|", worst)
    assert worst < 1e-9


if __name__ == "__main__":
    main()
