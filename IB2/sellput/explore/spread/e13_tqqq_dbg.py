import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
t = "TQQQ"
daily, q, feats, ch = load_local(t, end=date(2026, 8, 31))
print(SP.__dict__.get("integrity", None))
import margin
print(margin.integrity(daily))
F = feats_plus(daily, q, feats)
sp = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7)
f, paths = trades_for(ch, daily, F, sp, None, *SP.REPORT, ticker=t, allow=allow_by(F, pl.col("vrp") >= 0.15))
print(f.select("t", "E", "S", "K_short", "K_long", "credit", "mid_credit", "delta", "iv", "exit", "exit_date", "exit_cost", "hold", "pnl", "ror").sort("t"))
print(daily.filter(pl.col("date").is_between(date(2025, 9, 20), date(2026, 8, 31))).select(pl.col("close").min(), pl.col("close").max(), pl.col("close").first(), pl.col("close").last()))
