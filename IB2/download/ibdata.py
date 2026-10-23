"""IB 历史 bar：任意合约 / 频率，精确拿到 [start, end] → data/local 的 hive 数据集 ib_<bar>/underlying=<合约>/（经 hive.path；本机数据，不同步 bucket）。
改 main() 里的参数后直接运行。

为什么这样翻页、哪些 IB 行为是实测出来的：.agents/notes/implemented/architecture/2026-09-25-ib-bars-any-contract-any-frequency.md
"""
from __future__ import annotations

import codecs
import logging
import re
import time as _time
from collections import deque
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
from ib_async import IB, Contract, RequestError

import hive
from paths import LOCAL

log = logging.getLogger("ibdata")
ET = ZoneInfo("US/Eastern")
D = timedelta(days=1)

_UNIT = {"secs": 1, "min": 60, "mins": 60, "hour": 3600, "hours": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}
PERIODS = {"1 week": "1w", "1 month": "1mo"}  # IB 原生周/月 bar 会在 endDateTime 处截成半根，改由日线本地聚合

# IB "Step Sizes" 表的档位：(durationStr, 保证能回看的最短跨度, 用这档的 bar 秒数下限, 上限)。
# 只用这些档：自造 "366 D" 会 Error 366，"365 D" 则被当成 365 根 bar。1 M 按最短的月算 28 天。
# 大档的下限是实测定的，比官方表放得更宽（1 secs 例外：超过 1800 S 报 invalid step）。
# 取值原则：让单页不超过约 5000 根，且实测单页最快。数据见 .agents/notes/implemented/architecture/2026-09-26-ib-bars-fixed-chunks-serial.md
STEPS = [
    ("60 S", timedelta(seconds=60), 1, 60), ("120 S", timedelta(seconds=120), 1, 120),
    ("1800 S", timedelta(seconds=1800), 1, 1800), ("3600 S", timedelta(seconds=3600), 5, 3600),
    ("14400 S", timedelta(seconds=14400), 10, 10800), ("28800 S", timedelta(seconds=28800), 30, 28800),
    ("1 D", D, 5, 86400), ("2 D", 2 * D, 15, 86400), ("1 W", 7 * D, 30, 86400),
    ("1 M", 28 * D, 120, 86400), ("1 Y", 365 * D, 3600, 86400),
]


def bar_seconds(bar: str) -> int:
    n, unit = bar.split()
    return int(n) * _UNIT[unit]


_SENT: deque = deque()  # (monotonic, 请求, 计数)：只记 ≤30 秒 bar 的请求


def pace(req: tuple, cost: int) -> None:
    """IB 只对 ≤30 秒 bar 限流：同一请求 15s 内不可重发；2s 内 <6 次；任意 10 分钟 ≤60 次；BID_ASK 每次算 2 次。
    按滑动窗口卡到刚好不违规（边界各留一点余量），而不是每页固定睡 10s：60 页以内几乎不用等。"""
    while True:
        now = _time.monotonic()
        while _SENT and now - _SENT[0][0] > 610:
            _SENT.popleft()
        wait = max([t + 15.5 - now for t, r, _ in _SENT if r == req], default=0)
        for window, cap in ((2.2, 5), (610, 60)):
            inside = [(t, c) for t, _, c in _SENT if now - t < window]
            used = sum(c for _, c in inside) + cost
            for t, c in inside:  # 从最早的开始等它滑出窗口，直到装得下
                if used <= cap:
                    break
                used, wait = used - c, max(wait, t + window - now)
        if wait <= 0:
            break
        log.info("pacing: wait %.1fs", wait)
        _time.sleep(wait)
    _SENT.append((_time.monotonic(), req, cost))


def hist(ib: IB, contract: Contract, timeout: float = 60, **kw) -> list:
    """reqHistoricalData，失败重试 2 次后抛。ib_async 默认把报错和超时都吞成 []，
    和"这段没数据"分不开：报错靠 RaiseRequestErrors 抛出来，超时按耗时认出来。"""
    for i in range(3):
        if bar_seconds(kw["barSizeSetting"]) <= 30:
            pace((contract.conId, *map(str, kw.values())), 2 if kw.get("whatToShow") == "BID_ASK" else 1)
        t0 = _time.monotonic()
        prev, ib.RaiseRequestErrors = ib.RaiseRequestErrors, True
        try:
            bars = ib.reqHistoricalData(contract, timeout=timeout, **kw)
        except RequestError as e:
            msg = codecs.decode(e.message, "unicode_escape") if "\\u" in e.message else e.message  # 中文网关发字面 \uXXXX
            if e.code == 162 and ("query returned no data" in msg.lower() or "查询未返回数据" in msg):
                return []
            err: Exception = e
        else:
            if bars or _time.monotonic() - t0 < timeout * 0.95:
                return list(bars)
            err = TimeoutError(f"reqHistoricalData timed out after {timeout}s")
        finally:
            ib.RaiseRequestErrors = prev
        if i == 2:
            raise err
        log.warning("retry %d after %s", i + 1, err)
        _time.sleep(2 * (i + 1))


def plan(start: datetime, end: datetime, bar_sec: int) -> list[tuple[datetime, str]]:
    """把 [start, min(end, now)) 从后往前切成 (排他终点, duration)。每块用该 bar size 允许的最大档，
    最后一块用刚好够覆盖的最小档。实测每档回看都不少于它的墙钟跨度（duration 按交易时间计会跳过闭市，
    只会看得更远），所以每块只靠自己的请求就能覆盖。
    不并发：IB 对同一合约的历史请求是排队处理的，实测 1 min 一个月：串行 16–25s，4 路 50s，8 路 155s（排队超时）。"""
    ladder = [s for s in STEPS if s[2] <= bar_sec <= s[3]]
    cursor, out = min(end, datetime.now(start.tzinfo)), []
    while cursor > start:
        dur, span = next((s[:2] for s in ladder if cursor - start <= s[1]), ladder[-1][:2])
        out.append((cursor, dur))
        cursor -= span
    return out


def fetch(ib: IB, contract: Contract, start: date | datetime, end: date | datetime, bar: str = "1 day",
          what: str = "TRADES", rth: bool = True, drop_forming: bool = True) -> pl.DataFrame:
    """[start, end] 的 bar。date = 整天（含 end 当天）；datetime = 瞬时（不含 end），naive 按交易所时区。

    date 列：日内是 bar 起点（交易所时区，formatDate=1），日/周/月是交易日。drop_forming 丢掉还没走完的那根。
    """
    if bar in PERIODS:
        return resample(fetch(ib, contract, start, end, "1 day", what, rth, drop_forming), bar, drop_forming)
    if contract.secType in ("FUT", "OPT", "FOP", "WAR"):
        contract.includeExpired = True
    if not any(ib.qualifyContracts(contract)):
        raise ValueError(f"cannot qualify {contract}")
    details = ib.reqContractDetails(contract)
    d = details[0] if details else None
    tz = ZoneInfo(d.timeZoneId) if d and d.timeZoneId else ET  # 按交易所时区切日，否则港股日线会被截出半根
    bar_sec, daily = bar_seconds(bar), bar == "1 day"

    def at(v: date | datetime, is_end: bool) -> datetime:
        if isinstance(v, datetime) and not daily:
            return v if v.tzinfo else v.replace(tzinfo=tz)
        return datetime.combine((v.date() if isinstance(v, datetime) else v) + D * is_end, time(), tz)

    s, e = at(start, False), at(end, True)
    pages = plan(s, e, bar_sec)
    if contract.secType == "CONTFUT":  # CONTFUT 带 endDateTime 会 Error 10339：只能一次请求、截止到现在
        pages = plan(s, datetime.now(tz), bar_sec)
        if len(pages) > 1:
            raise ValueError(f"CONTFUT cannot page and {s}..now needs {len(pages)} requests; use a dated FUT")
        pages = [("", dur) for _, dur in pages]
    key = (lambda b: datetime.combine(b.date, time(), tz)) if daily else (lambda b: b.date)
    got = {}
    for end_dt, dur in pages:
        bars = hist(ib, contract, endDateTime=end_dt, durationStr=dur, barSizeSetting=bar,
                    whatToShow=what, useRTH=rth, formatDate=1)
        log.info("end<%s dur=%-7s -> %4d bars", end_dt or "now", dur, len(bars))
        got.update((key(b), b) for b in bars)  # 相邻块在边界上会重叠，按 key 去重
    bars = [got[k] for k in sorted(got) if s <= k < e]
    df = pl.DataFrame(
        [(b.date, contract.symbol, b.open, b.high, b.low, b.close, b.volume, b.average, b.barCount) for b in bars],
        schema={"date": pl.Date if daily else pl.Datetime("us", tz.key), "symbol": pl.String,
                "open": pl.Float64, "high": pl.Float64, "low": pl.Float64, "close": pl.Float64,
                "volume": pl.Float64, "vwap": pl.Float64, "bar_count": pl.Int64},
        orient="row",
    )
    if not drop_forming:
        return df
    now = datetime.now(tz)
    if not daily:
        return df.filter(pl.col("date") <= now - timedelta(seconds=bar_sec))
    hours = (d.liquidHours if rth else d.tradingHours) if d else ""  # 半日市 / 期货的收盘时刻从这里来
    close = max(re.findall(rf"-{now:%Y%m%d}:(\d{{4}})", hours), default="1600")
    return df.filter(pl.col("date") != now.date()) if f"{now:%H%M}" < close else df


def resample(daily: pl.DataFrame, bar: str, drop_forming: bool = True) -> pl.DataFrame:
    """日线 → 自然周（周一起）/ 自然月，标签取期内最后一个交易日；vwap 按量加权，无量（MIDPOINT）取均值。"""
    period = pl.col("date").dt.truncate(PERIODS[bar])
    if drop_forming:
        daily = daily.filter(period < pl.lit(date.today()).dt.truncate(PERIODS[bar]))
    v = pl.col("volume")
    return (
        daily.group_by(period.alias("_p"), maintain_order=True)
        .agg(pl.col("date").last(), pl.col("symbol").first(), pl.col("open").first(), pl.col("high").max(),
             pl.col("low").min(), pl.col("close").last(), v.sum(),
             pl.when((v > 0).all()).then((pl.col("vwap") * v).sum() / v.sum()).otherwise(pl.col("vwap").mean()).alias("vwap"),
             pl.col("bar_count").sum())
        .drop("_p")
        .sort("date")
    )


def default_path(contract: Contract, start, end, bar: str, what: str = "TRADES", rth: bool = True, root: Path = LOCAL) -> Path:
    """ib_<bar>/underlying=<合约>/ 下的 SOXL_1d_20240101_20260901.parquet / ESZ6_FUT_1h_… / EUR.USD_CASH_5m_MIDPOINT_ETH_…"""
    stamp = lambda v: f"{v:%Y%m%dT%H%M}" if isinstance(v, datetime) else f"{v:%Y%m%d}"
    n, unit = bar.split()
    label = contract.symbol if contract.secType == "STK" else f"{contract.localSymbol or contract.symbol}_{contract.secType}"
    code = n + ("mo" if unit == "month" else unit[0])
    parts = [label.replace(" ", ""), code, None if what == "TRADES" else what,
             None if rth or bar_seconds(bar) >= 86400 else "ETH", stamp(start), stamp(end)]
    return hive.path(f"ib_{code}", parts[0], "_".join(p for p in parts if p) + ".parquet", root=root)


def main() -> None:
    from ib_async import ContFuture, Forex, Future, Index, Stock  # noqa: F401

    # ======================= 改这里，然后直接运行本文件 =======================
    contract = Stock("SOXL", "SMART", "USD")
    # contract = Forex("EURUSD") / Index("SPX", "CBOE") / Future("ES", "202612", "CME") / ContFuture("ES", "CME")
    start, end = date(2026, 8, 1), date(2026, 9, 1)  # 或 datetime(2026, 9, 1, 9, 30)
    bar = "1 min"   # "1 secs" .. "8 hours", "1 day", "1 week", "1 month"
    what = "TRADES"  # 或 "MIDPOINT"（FX / CMDTY 没有 TRADES）/ "BID_ASK" / "ADJUSTED_LAST" ...
    rth = True      # False = 含盘前盘后
    # ==========================================================================

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("ib_async").setLevel(logging.WARNING)
    ib = IB()
    ib.connect("127.0.0.1", 4002, clientId=2, timeout=15)
    try:
        df = fetch(ib, contract, start, end, bar, what, rth)
    finally:
        ib.disconnect()
    print(df)
    if df.height:
        path = default_path(contract, start, end, bar, what, rth)
        hive.write(df, path.parents[1].name, path.parent.name.split("=", 1)[1], path.name, root=LOCAL)
        log.info("wrote %s (%d rows)", path, df.height)


if __name__ == "__main__":
    main()
