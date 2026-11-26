"""ThetaData stock EOD vs yfinance / Futu (1m -> daily) / IB daily, field by field.

ThetaData stock EOD is not a hive dataset (endpoint removed from download/), so the
raw response is cached here under _td/ for this comparison only.
"""

import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "download"))
import hive
import thetadl
import yfdata
from paths import EXTRA, LOCAL

SYMS = ["SOXL", "IWM", "SPY", "QQQ"]
A, B = date(2023, 6, 1), date(2026, 10, 30)
OHLC = ["open", "high", "low", "close"]
CACHE = Path(__file__).with_name("_td")
TICK = 0.005


def theta(sym):
    p = CACHE / f"{sym}_eod.parquet"
    if not p.exists():
        CACHE.mkdir(exist_ok=True)
        c = thetadl.make_client("free")
        parts = [c.stock_history_eod(sym, date(y, 1, 1) if y > A.year else A,
                                     date(y, 12, 31) if y < B.year else B)
                 for y in range(A.year, B.year + 1)]
        pl.concat(parts).write_parquet(p)
    d = pl.read_parquet(p)
    return d.select(pl.col("created").dt.date().alias("date"), *OHLC, pl.col("volume").cast(pl.Float64))


def early_closes():
    d = pl.concat([pl.read_parquet(EXTRA / "ref" / "calendar" / f"calendar_{y}.parquet")
                   for y in range(A.year, B.year + 1)])
    return d.filter(pl.col("type") == "early_close").select(
        pl.col("date").str.to_date(), pl.col("close").str.to_time("%H:%M:%S").alias("end"))


def futu(sym):
    f = hive.read("ohlc_1m", sym, A, B).select(
        (pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S") - pl.duration(minutes=1)).alias("t"),
        *OHLC, "volume")
    f = f.with_columns(pl.col("t").dt.date().alias("date"), pl.col("t").dt.time().alias("tm"))
    f = f.join(early_closes(), on="date", how="left").with_columns(pl.col("end").fill_null(pl.time(16)))
    rth = (pl.col("tm") >= pl.time(9, 30)) & (pl.col("tm") < pl.col("end"))
    return f.sort("t").group_by("date").agg(
        pl.col("open").filter(rth).first(), pl.col("high").filter(rth).max(),
        pl.col("low").filter(rth).min(), pl.col("close").filter(rth).last(),
        pl.col("volume").filter(rth).sum().alias("volume"),
        pl.col("volume").sum().alias("volume_all"),
        pl.col("high").max().alias("high_all"), pl.col("low").min().alias("low_all"))


def sources(sym):
    out = {"td": theta(sym),
           "yf": yfdata.daily(sym).select("date", *OHLC, pl.col("volume").cast(pl.Float64)),
           "fu": futu(sym)}
    try:
        out["ib"] = hive.read("ib_1d", sym, root=LOCAL).select("date", *OHLC, "volume")
    except FileNotFoundError:
        pass
    return {k: v.filter(pl.col("date").is_between(A, B)) for k, v in out.items()}


def pair(sym, s, a, b):
    j = s[a].join(s[b], on="date", suffix="_b")
    row = {"sym": sym, "pair": f"{a}-{b}", "n": j.height}
    for c in OHLC:
        e = (j[c] - j[f"{c}_b"]).abs()
        row[f"{c}_eq"] = round(float((e < TICK).mean()), 4)
        row[f"{c}_max"] = round(float(e.max()), 3)
    row["vol_ratio"] = round(float((j["volume"] / j["volume_b"]).median()), 4)
    return row


def majority(sym, s):
    """Per field: who disagrees with the other two of td/yf/fu when exactly one does."""
    j = s["td"].join(s["yf"], on="date", suffix="_yf").join(s["fu"], on="date", suffix="_fu")
    rows = []
    for c in OHLC:
        t, y, f = j[c], j[f"{c}_yf"], j[f"{c}_fu"]
        ty, tf, yf_ = (t - y).abs() < TICK, (t - f).abs() < TICK, (y - f).abs() < TICK
        rows.append({"sym": sym, "field": c, "n": j.height,
                     "all_eq": int((ty & tf).sum()),
                     "td_odd": int((~ty & ~tf & yf_).sum()),
                     "yf_odd": int((~ty & tf & ~yf_).sum()),
                     "fu_odd": int((ty & ~tf & ~yf_).sum()),
                     "all_diff": int((~ty & ~tf & ~yf_).sum())})
    return rows, j


def main():
    pl.Config.set_tbl_rows(100)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(250)
    pairs, votes, extra = [], [], []
    for sym in SYMS:
        s = sources(sym)
        for a, b in [("td", "yf"), ("td", "fu"), ("yf", "fu"), ("td", "ib"), ("ib", "yf"), ("ib", "fu")]:
            if a in s and b in s:
                pairs.append(pair(sym, s, a, b))
        r, j = majority(sym, s)
        votes += r
        # Does ThetaData high/low include extended hours? Compare to Futu RTH vs all-session.
        h_rth = ((j["high"] - j["high_fu"]).abs() < TICK).mean()
        h_all = ((j["high"] - j["high_all"]).abs() < TICK).mean()
        l_rth = ((j["low"] - j["low_fu"]).abs() < TICK).mean()
        l_all = ((j["low"] - j["low_all"]).abs() < TICK).mean()
        extra.append({"sym": sym, "td_high=fu_rth": round(h_rth, 4), "td_high=fu_all": round(h_all, 4),
                      "td_low=fu_rth": round(l_rth, 4), "td_low=fu_all": round(l_all, 4),
                      "td_vol/fu_rth": round(float((j["volume"] / j["volume_fu"]).median()), 4),
                      "td_vol/fu_all": round(float((j["volume"] / j["volume_all"]).median()), 4)})
        odd = j.filter((j["open"] - j["open_yf"]).abs() >= TICK).select(
            "date", "open", "open_yf", "open_fu").head(5)
        print(f"\n{sym} sample days where td open != yf open:\n{odd}")
    print("\n== pairwise (eq = |diff| < 0.005; vol_ratio = median a/b)")
    print(pl.DataFrame(pairs))
    print("\n== odd one out among td / yf / fu")
    print(pl.DataFrame(votes))
    print("\n== ThetaData session scope")
    print(pl.DataFrame(extra))


if __name__ == "__main__":
    main()
