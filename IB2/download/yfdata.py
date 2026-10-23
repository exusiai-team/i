"""yfinance 下载 → data/extra 的 hive 数据集（读写都经 hive.py）。

  yf_daily(ticker)  → yf_daily/underlying=<T>/<T>.parquet（^ 换成 _）：未复权 OHLC + adj，12 小时内的缓存直接用
  yf_close(sym)     → yf_adj/underlying=<S>/<S>.parquet（去掉 ^）：复权收盘 / 高 / 低，全历史，有缓存就不再下载
  yfraw(sym)        → yf_raw/underlying=<S>/<S>.parquet（去掉开头的 ^）：不复权收盘 + adj + 低 / 开，全历史，有缓存就不再下载
  earnings()        → yf_earnings/earnings.parquet：财报日期与盘前 / 盘后时间（每个标的最近 24 次）
  yf_intraday(ticker, interval) → yf_<interval>/underlying=<T>/<T>.parquet：含盘前盘后的分钟 / 小时线（未复权，美东时间）。
                      yfinance 只给滚动窗口（1h 约 730 天、5m 60 天、1m 7 天），每次下载与已有文件按时间戳合并，越攒越长。

命令行：python download/yfdata.py earnings        （重拉财报日期）
        python download/yfdata.py intraday IWM SPY （1h / 5m / 1m 三档盘前盘后线）
"""
from __future__ import annotations

import sys
import time

import polars as pl

import hive


def _key(dataset: str, ticker: str) -> str:
    """各数据集沿用的标的写法：yf_daily / 日内线 ^ 换成 _，yf_adj 去掉 ^，yf_raw 去掉开头的 ^。"""
    return {'yf_adj': ticker.replace('^', ''), 'yf_raw': ticker.lstrip('^')}.get(dataset, ticker.replace('^', '_'))


def _path(dataset: str, ticker: str):
    k = _key(dataset, ticker)
    return k, hive.path(dataset, k, f'{k}.parquet')


EARNINGS_UNIVERSE = (
    "AAPL MSFT NVDA AMZN META GOOGL TSLA NFLX AMD AVGO CRM ORCL ADBE INTC MU QCOM COST WMT JPM GS BAC V MA DIS NKE "
    "SBUX MCD BA CAT UNH JNJ PFE MRK LLY ABBV XOM CVX PYPL SHOP UBER ABNB SNOW PLTR COIN CRWD PANW LULU TGT HD LOW "
    "SMCI ARM DELL MRVL AMAT LRCX NOW INTU TXN IBM CSCO ACN FDX UPS WFC C MS SCHW AXP DE GE HON RTX LMT CMG DPZ "
    "ROKU SNAP PINS RBLX DDOG NET ZS MDB TTD ENPH FSLR RIVN LCID NIO BABA PDD JD BIDU").split()


def yf_daily(ticker: str, start: str = "1990-01-01") -> pl.DataFrame:
    """yfinance 日线（未复权 close + 复权 adj）。"""
    k, p = _path('yf_daily', ticker)
    if p.exists() and (time.time() - p.stat().st_mtime) < 12 * 3600:
        return hive.read('yf_daily', k)
    import yfinance as yf
    h = yf.Ticker(ticker).history(start=start, auto_adjust=False, actions=False)
    df = pl.from_pandas(h.reset_index()).select(
        pl.col("Date").dt.date().alias("date"), pl.col("Open").alias("open"), pl.col("High").alias("high"),
        pl.col("Low").alias("low"), pl.col("Close").alias("close"), pl.col("Adj Close").alias("adj"),
        pl.col("Volume").alias("volume"))
    hive.write(df, 'yf_daily', k, p.name)
    return df


def yf_close(sym: str) -> pl.DataFrame:
    """复权日线（收盘、低、高）。"""
    k, p = _path('yf_adj', sym)
    if p.exists():
        return hive.read('yf_adj', k)
    import yfinance as yf
    h = yf.Ticker(sym).history(period="max", auto_adjust=True)
    df = pl.DataFrame({"date": [d.date() for d in h.index], "close": h["Close"].to_numpy(), "low": h["Low"].to_numpy(),
                       "high": h["High"].to_numpy()})
    hive.write(df, 'yf_adj', k, p.name)
    return df


def yfraw(sym: str) -> pl.DataFrame:
    """不复权日线（VIX 存为 raw_VIX）。"""
    k, p = _path('yf_raw', sym)
    if not p.exists():
        import yfinance as yf
        h = yf.Ticker(sym).history(period="max", auto_adjust=False)
        hive.write(pl.DataFrame({"date": [d.date() for d in h.index], "close": h["Close"].to_numpy(),
                                 "adj": h["Adj Close"].to_numpy(), "low": h["Low"].to_numpy(), "open": h["Open"].to_numpy()}),
                   'yf_raw', k, p.name)
    return hive.read('yf_raw', k)


INTRADAY_PERIOD = {"1h": "730d", "5m": "60d", "1m": "7d"}


def yf_intraday(ticker: str, interval: str = "1h", refresh: bool = True) -> pl.DataFrame:
    """含盘前盘后（prepost）的日内线：ts（美东，带时区）、open / high / low / close / volume，未复权。
    refresh=False 只读已有文件；否则拉 yfinance 当前可得的窗口，与已有文件按 ts 合并（新值覆盖旧值）。"""
    ds = f'yf_{interval}'
    k, p = _path(ds, ticker)
    old = hive.read(ds, k) if p.exists() else None
    if not refresh and old is not None:
        return old
    import yfinance as yf
    h = yf.Ticker(ticker).history(period=INTRADAY_PERIOD[interval], interval=interval, prepost=True,
                                  auto_adjust=False, actions=False)
    if h.empty:
        raise RuntimeError(f"yfinance 没有返回 {ticker} {interval} 日内线")
    new = pl.from_pandas(h.reset_index().rename(columns={h.index.name or "index": "ts"})).select(
        pl.col("ts").dt.convert_time_zone("America/New_York"), pl.col("Open").alias("open"), pl.col("High").alias("high"),
        pl.col("Low").alias("low"), pl.col("Close").alias("close"), pl.col("Volume").cast(pl.Float64).alias("volume"))
    df = new if old is None else pl.concat([old.filter(~pl.col("ts").is_in(new["ts"])), new]).sort("ts")
    hive.write(df, ds, k, p.name)
    return df


def earnings(universe=EARNINGS_UNIVERSE, limit: int = 24) -> pl.DataFrame:
    """财报日期（美东时间，含盘前/盘后）→ yf_earnings/earnings.parquet。单个标的失败只打印，不中断。"""
    import pandas as pd
    import yfinance as yf
    rows = []
    for s in universe:
        try:
            e = yf.Ticker(s).get_earnings_dates(limit=limit)
            if e is None or e.empty:
                print(s, "none")
                continue
            e = e.reset_index()
            for _, r in e.iterrows():
                ts = r.iloc[0]
                est, eps = r.get("EPS Estimate"), r.get("Reported EPS")
                rows.append({"sym": s, "ts": ts.tz_convert("America/New_York").to_pydatetime().replace(tzinfo=None),
                             "eps_est": float(est) if pd.notna(est) else None, "eps": float(eps) if pd.notna(eps) else None})
            print(s, len(e), flush=True)
        except Exception as ex:  # noqa: BLE001  yfinance 对个别标的报错不影响其余标的
            print(s, "ERR", str(ex)[:100])
        time.sleep(0.5)
    df = pl.DataFrame(rows, infer_schema_length=None).with_columns(pl.col("ts").dt.date().alias("d"),
                                                                   pl.col("ts").dt.hour().alias("hr"))
    hive.write(df, 'yf_earnings', None, 'earnings.parquet')
    return df


if __name__ == "__main__":
    if sys.argv[1:2] == ["intraday"] and sys.argv[2:]:
        for t in sys.argv[2:]:
            for iv in INTRADAY_PERIOD:
                d = yf_intraday(t, iv)
                print(t, iv, d.height, d["ts"].min(), d["ts"].max())
        sys.exit(0)
    if sys.argv[1:] != ["earnings"]:
        sys.exit(__doc__)
    out = earnings()
    print(out.shape, out["d"].min(), out["d"].max())
    print(out.group_by("hr").len().sort("hr"))
