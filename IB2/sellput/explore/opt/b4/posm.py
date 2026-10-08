"""B4 的 README 口径月胜率与 iwm_fri2 成交数（$25k，slip 0.5 / 1.0）。"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402
import polars as pl  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402
from bt import stats  # noqa: E402

off = gl.Offline()
S._FOMC = frozenset(S._FOMC - {gl.FOMC_PATCH})
off.tier = S.TIERS["B4"]
cal = off.calendar()
sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
for slip in (0.5, 1.0):
    off._streams_cache.pop(slip, None)
    tr = off.flatten(off.load_streams(slip))
    eq, done, _ = tail.portfolio_tail(tr, cal, 0.1, 25000, spot, sym, S.TAIL_SCEN, S.TAIL_CAP["B4"])
    st = stats(eq.with_columns(pl.col("equity") / 25000))
    print(slip, round(st["cagr"] * 100, 1), round(st["maxdd"] * 100, 2), "pos_m", round(st["pos_m"] * 100),
          "fri2 fills", sum(1 for x, u in done if x.info["stream"] == "iwm_fri2"),
          "of", sum(1 for x in tr if x.info["stream"] == "iwm_fri2"))
