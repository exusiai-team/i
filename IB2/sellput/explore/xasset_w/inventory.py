"""跨标的 IWMW 移植前的数据盘点：各标的期权 EOD 的起止、call/put、按到期星期几的周数（挂牌时间）、行权价间距中位数。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "download"))
import polars as pl
import thetadl

SYMS = {"IWM": 50, "SPY": 50, "QQQ": 50, "SOXL": 45, "SOXX": 50, "TQQQ": 45, "NVDA": 14, "TSLA": 14, "AAPL": 14, "AMZN": 14,
        "GOOGL": 14, "META": 14, "MSFT": 14, "EEM": 50, "GLD": 50, "SLV": 50, "TLT": 50, "XLE": 50, "IBIT": 50}
for s, d in SYMS.items():
    for ep in ("option-eod",):
        try:
            q = thetadl.load_cached(ep, s, {"max_dte": d}, lazy=True)
        except FileNotFoundError as e:
            print(s, "no", ep); continue
        df = (q.filter((pl.col("expiration") - pl.col("date")).dt.total_days() <= 7)
              .select("date", "expiration", "right", "strike").collect())
        if not df.height:
            print(s, "empty"); continue
        exps = df.select("expiration").unique().with_columns(wd=pl.col("expiration").dt.weekday())
        first = exps.group_by("wd").agg(pl.col("expiration").min().alias("first"), pl.len().alias("n")).sort("wd")
        rights = df["right"].unique().to_list()
        print(f"{s:5s} {df['date'].min()}..{df['date'].max()} rights={rights} "
              + " ".join(f"wd{r['wd']}:{r['first']}({r['n']})" for r in first.iter_rows(named=True)))
