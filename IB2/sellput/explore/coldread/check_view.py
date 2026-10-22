"""thetadl 研究视图：_clock 的整数美东墙钟 vs 逐行换算时区（_clock 返回 None），load_cached（惰性 / 非惰性）与
load_range(download=False) 逐值相同。挑带夏令时切换的月份。用法：python -B check_view.py"""
import sys
import time
from datetime import date
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / "download"))
import thetadl as T  # noqa: E402
from paths import THETA_EXTRA  # noqa: E402

CASES = [  # (端点, 标的, 参数, 起, 止)
    ("option-quote", "SPY", {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}, date(2026, 3, 1), date(2026, 3, 31)),
    ("option-quote", "IWM", {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}, date(2025, 10, 27), date(2025, 11, 7)),
    ("option-quote", "QQQ", {"interval": "1m", "start": "1500", "end": "1600", "max_dte": 10}, date(2024, 3, 4), date(2024, 3, 15)),
    ("option-quote", "IWM", {"interval": "1m", "start": "1330", "end": "1400", "max_dte": 5}, date(2024, 3, 8), date(2024, 3, 12)),
    ("option-oi", "SPY", {"max_dte": 50}, date(2025, 3, 1), date(2025, 3, 31)),
    ("option-at-time", "IWM", {"time": "1550", "max_dte": 10}, date(2024, 11, 1), date(2024, 11, 30)),
    ("option-eod", "IWM", {"max_dte": 50}, date(2024, 3, 1), date(2024, 3, 31)),
]
fast_clock = T._clock
bad = 0
for ep, sym, p, a, b in CASES:
    out = {}
    for mode in ("fast", "slow"):
        T._clock = fast_clock if mode == "fast" else (lambda *x: None)
        t0 = time.perf_counter()
        try:
            r = {"lazy": T.load_cached(ep, sym, p, a, b, cache=THETA_EXTRA, lazy=True).collect(),
                 "eager": T.load_cached(ep, sym, p, a, b, cache=THETA_EXTRA),
                 "range": T.load_range(ep, sym, a, b, p, cache=THETA_EXTRA, download=False)}
        except (FileNotFoundError, RuntimeError) as e:
            r = {"error": str(e)[:80]}
        out[mode] = (r, time.perf_counter() - t0)
    (f, tf), (s, ts) = out["fast"], out["slow"]
    if "error" in f or "error" in s:
        print(ep, sym, p, "skip:", f.get("error") or s.get("error"))
        continue
    same = all(f[k].equals(s[k]) for k in f)
    bad += not same
    print(f"{ep:15s} {sym:5s} {a}..{b} rows {f['eager'].height:>9} {'same' if same else 'DIFF'}  fast {tf:.2f}s slow {ts:.2f}s")
T._clock = fast_clock
sys.exit(1 if bad else 0)
