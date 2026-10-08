"""财报事件原始期权盘口 → data/theta/raw/earn/：每个事件 1 次请求，保留全部 SDK 字段。

盘后（≥16:00）公布：入场 = 公布日收盘，出场 = 下一交易日收盘。
盘前（<9:30）公布：入场 = 前一交易日收盘，出场 = 公布日收盘。
盘中公布（极少）跳过。财报日期来自 data/yf/earnings.parquet（python download/yfdata.py earnings）。
事件表是研究输入，写到 sellput/explore/theta_raw_refresh/_events.parquet，不进入原始行情目录。
"""
from __future__ import annotations

import sys

import polars as pl

from paths import THETA, YF, IB2
from thetadl import FIRST, Downloader, SingleSession, et_today, make_client, plan_events
from yfdata import yf_daily

OUT = THETA / "earn"
EVENTS = IB2 / "sellput" / "explore" / "theta_raw_refresh" / "_events.parquet"


def events() -> pl.DataFrame:
    cal = yf_daily("SPY")["date"].to_list()
    nxt = {d: cal[i + 1] for i, d in enumerate(cal[:-1])}
    prv = {d: cal[i - 1] for i, d in enumerate(cal[1:], 1)}
    e = pl.read_parquet(YF / "earnings.parquet").filter(pl.col("d") > FIRST, pl.col("d") < et_today())
    rows = []
    for r in e.iter_rows(named=True):
        hm = r["ts"].hour + r["ts"].minute / 60
        d = r["d"]
        if d not in nxt or d not in prv:
            continue
        if hm >= 16:
            a, b = d, nxt[d]
        elif hm < 9.5:
            a, b = prv[d], d
        else:
            continue
        rows.append({"sym": r["sym"], "d": d, "when": "amc" if hm >= 16 else "bmo", "entry": a, "exit": b})
    return pl.DataFrame(rows).unique(["sym", "entry"]).sort("entry")


def main():
    ev = events().filter(pl.col("exit") < et_today())
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    ev.write_parquet(EVENTS)
    jobs = plan_events(EVENTS, {"max_dte": 21, "right": "both"}, OUT)
    if all(job.done() for job in jobs):
        return 0
    with SingleSession():
        stats = Downloader(make_client(), log=lambda s: print(s, flush=True)).run(jobs)
    return 1 if stats["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
