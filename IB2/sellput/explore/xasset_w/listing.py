"""各标的周度到期按星期几的连续挂牌起点（此后每周都有）、行权价间距、20 日已实现波动的 IS 中位数（相对 IWM）。"""
import sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "download"))
import numpy as np
import polars as pl
import thetadl
from paths import YF

S0, IS_END = date(2020, 12, 1), date(2025, 9, 24)
SYMS = {"IWM": 50, "SPY": 50, "QQQ": 50, "SOXL": 45, "SOXX": 50, "GLD": 50, "SLV": 50, "TLT": 50, "EEM": 50, "XLE": 50,
        "IBIT": 50, "NVDA": 14, "TSLA": 14, "AAPL": 14, "AMZN": 14, "GOOGL": 14, "META": 14, "MSFT": 14}


def cont_start(exps: list, wd: int, end: date):
    """该星期几的到期从哪天起每周都有（往回数，直到连续缺 2 周以上）。"""
    s = sorted(e for e in exps if e.weekday() == wd)
    if not s:
        return None, 0
    have = set(s)
    d, miss, first = s[-1], 0, s[-1]
    while d >= s[0]:
        if d in have:
            first, miss = d, 0
        else:
            miss += 1
            if miss > 2:
                break
        d -= timedelta(days=7)
    return first, sum(1 for e in s if e >= first)


def rv(sym):
    p = YF / f"{sym}.parquet"
    if not p.exists():
        return None
    df = pl.read_parquet(p).sort("date").filter((pl.col("date") >= S0) & (pl.col("date") <= IS_END))
    c = df["adj_close" if "adj_close" in df.columns else "close"].to_numpy()
    x = np.diff(np.log(c))
    r = np.array([x[i - 20:i].std(ddof=1) * np.sqrt(252) for i in range(20, len(x))])
    return float(np.median(r))


base = rv("IWM")
for s, d in SYMS.items():
    try:
        q = thetadl.load_cached("option-eod", s, {"max_dte": d}, date(2020, 1, 1), date(2026, 10, 9), lazy=True)
    except FileNotFoundError:
        print(s, "no data"); continue
    df = q.filter((pl.col("expiration") - pl.col("date")).dt.total_days() <= 10).select("date", "expiration", "strike", "right").collect()
    exps = df["expiration"].unique().to_list()
    end = df["date"].max()
    parts = []
    for wd, nm in enumerate("一二三四五"):
        f, n = cont_start(exps, wd, end)
        if f:
            parts.append(f"周{nm}:{f}({n})")
    # 行权价间距：最近到期、put，近月中位数
    last = df.filter(pl.col("date") == pl.col("date").max())
    e0 = last["expiration"].min()
    k = np.sort(last.filter((pl.col("expiration") == e0) & (pl.col("right") == "P"))["strike"].unique().to_numpy())
    r = rv(s)
    print(f"{s:5s} {df['date'].min()}..{end} rv={'' if r is None else f'{r:.3f} ×{r / base:.2f}'} "
          f"间距中位={np.median(np.diff(k)) if len(k) > 1 else None} " + " ".join(parts))
