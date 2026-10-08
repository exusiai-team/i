"""Offline B4/B4X baseline replay; never writes outside this research directory.

Run from workspace root: PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 \
  .venv/Scripts/python.exe -B IB2/sellput/explore/opt/b7_research/baseline.py
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path[:0] = [str(OPT / "b2_gate_research"), str(OPT)]
import gate_lib as gl  # noqa: E402

FIELDS = ("cagr", "dd", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "peak_util")
TIERS = ("B4", "B4X")
BASES = ("readme", "patched")
REFERENCE = OPT / "b4" / "out" / "metrics_B4_B4X.csv"
OUT = HERE / "out"


def replay(off, tier, basis, slip, calendar, spot, sym):
    import strategy as S
    import tail
    original = S._FOMC
    try:
        S._FOMC = original if basis == "patched" else frozenset(original - {gl.FOMC_PATCH})
        off.tier = S.TIERS[tier]
        off._streams_cache.pop(slip, None)
        trades = off.flatten(off.load_streams(slip))
        return trades
    finally:
        S._FOMC = original
        off._streams_cache.pop(slip, None)


def main():
    off = gl.Offline()  # blocks network; cached transactions only; missing files fail closed
    import strategy as S
    import tail
    from g17_verify import sharpe_full
    reference = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): r
                 for r in csv.DictReader(REFERENCE.open(encoding="utf-8", newline=""))}
    if len(reference) != 24:
        raise RuntimeError(f"Expected 24 reference conditions, got {len(reference)}")
    calendar = off.calendar()
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)}
            for s in ("IWM", "SPY")}
    rows, days = [], []
    max_err = 0.0
    for tier in TIERS:
        for basis in BASES:
            for slip in gl.SLIPS:
                trades = replay(off, tier, basis, slip, calendar, spot, sym)
                for capital in gl.CAPITALS:
                    eq, done, cuts = tail.portfolio_tail(trades, calendar, gl.RISK_FRAC, capital, spot, sym,
                                                         S.tail_scen(tier), S.TAIL_CAP[tier])
                    scaled = eq.with_columns(pl.col("equity") / capital)
                    r = off.report(scaled)
                    actual = {"tier": tier, "basis": basis, "slip": slip, "capital": capital,
                              **{k: float(r[k]) for k in FIELDS if k != "sharpe" and k != "peak_util"},
                              "sharpe": float(sharpe_full(scaled)), "peak_util": float(eq["util"].max()),
                              "cuts": int(cuts), "trades": len(done)}
                    want = reference[(tier, basis, slip, capital)]
                    for k in FIELDS:
                        a, b = actual[k], float(want[k])
                        err = abs(a - b)
                        max_err = max(max_err, err)
                        if not math.isclose(a, b, abs_tol=1e-10, rel_tol=1e-10):
                            raise AssertionError(f"{tier}/{basis}/{slip}/{capital}/{k}: {a} != {b}")
                    if actual["cuts"] != int(want["cuts"]):
                        raise AssertionError(f"cut mismatch: {actual}, reference={want['cuts']}")
                    rows.append(actual)
                    for d, e, u in eq.iter_rows():
                        days.append((tier, basis, slip, capital, d, e, u))
    summary = {"date_first": str(calendar[0]), "date_last": str(calendar[-1]), "days": len(calendar),
               "conditions": len(rows), "max_abs_metric_diff": max_err, "results": rows}
    OUT.mkdir(exist_ok=True)
    (OUT / "baseline.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    pl.DataFrame(days, orient="row", schema=["tier", "basis", "slip", "capital", "date", "equity", "util"]).write_parquet(OUT / "baseline_daily.parquet")
    for tier in TIERS:
        x = next(r for r in rows if (r["tier"], r["basis"], r["slip"], r["capital"])
                 == (tier, "readme", 0.5, 25000))
        print(tier, "CAGR", round(x["cagr"] * 100, 2), "DD", round(x["dd"] * 100, 2),
              "Calmar", round(x["cagr"] / -x["dd"], 3), "trades", x["trades"])
    print("MATCH", len(rows), "conditions,", len(calendar), "dates; max metric abs error", max_err)


if __name__ == "__main__":
    main()
