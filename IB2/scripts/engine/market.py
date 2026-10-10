"""只读数据层：交易日、标的与指数日线、期权 EOD 链、分钟链与分钟路径（IB2/AGENTS.md 四"数据""可执行"）。
  数据覆盖从 data/ 动态读，不写死起止；只读，不联网，不写 data/。
  分钟快照（策略声明要的几个时刻的整条链）按月缓存到 scripts/_cache/minute/，原始文件更新后自动重建。
  MarketView(now) 是给策略的视图：只能看到 now 以前的数据，越界抛 FutureDataError。
  EOD 盘口与日线收盘在 spec.MARKET_CLOSE 起可见。"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from scripts import spec

IB2 = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(IB2 / "download"))
from paths import THETA, THETA_EXTRA, YF  # noqa: E402

CACHE = IB2 / "scripts" / "_cache"
CAL_TICKER = "^GSPC"
_SETTLE = {"RUTW": "^RUT", "SPXW": "^GSPC"}
_CHAIN_COLS = ["expiration", "strike", "right", "bid", "ask"]


class FutureDataError(LookupError):
    """策略试图读取决策时刻之后的数据。"""


@dataclass(frozen=True)
class Need:
    eod_max_dte: int = 14
    minutes: tuple[time, ...] = ()


def _month_end(a: date) -> date:
    return (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


class Market:
    def __init__(self, daily: dict, eod: dict, minute_snap: dict, minute_raw=None):
        self._daily = {k: v.sort("date") for k, v in daily.items()}
        self._close = {k: dict(zip(v["date"].to_list(), v["close"].to_list())) for k, v in self._daily.items()}
        self._eod = {s: {k[0]: g.select(_CHAIN_COLS) for k, g in df.partition_by("date", as_dict=True).items()}
                     for s, df in eod.items()}
        self._snap = {s: {(k[0], k[1]): g.select(_CHAIN_COLS) for k, g in df.partition_by(["date", "minute"], as_dict=True).items()}
                      for s, df in minute_snap.items()}
        self._raw = minute_raw           # (sym, day) -> LazyFrame 原始分钟报价；测试里为 None 时用 minute_snap
        self._mfull = minute_snap
        self._cal = sorted(self._close.get(CAL_TICKER, {}))

    # ---- 构造 ----
    @classmethod
    def from_frames(cls, daily: dict, eod: dict, minute: dict) -> "Market":
        return cls(daily, eod, minute)

    @classmethod
    def load(cls, needs: dict, start: date, end: date, tickers: tuple = ()) -> "Market":
        """needs：标的 → Need（或同字段的 dict）。tickers：另要的日线（如 ^VIX）。"""
        import thetadl
        needs = {s: n if isinstance(n, Need) else Need(**n) for s, n in needs.items()}
        names = {CAL_TICKER, *tickers, *(cls.settle_ticker(s) for s in needs)}
        daily = {t: _read_yf(t) for t in names}
        eod = {}
        for s, n in needs.items():
            q = (thetadl.load_cached("option-eod", s, {"max_dte": 50}, start, end, lazy=True)
                 .filter((pl.col("date") >= start) & (pl.col("date") <= end)
                         & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= n.eod_max_dte))
                 .select("date", *_CHAIN_COLS))
            eod[s] = q.collect()
        snap = {s: _minute_snapshots(s, n.minutes, start, end) for s, n in needs.items() if n.minutes}
        m = cls(daily, eod, snap, minute_raw=_raw_minutes)
        m._cal = m.days(start, end)
        return m

    @staticmethod
    def settle_ticker(underlying: str) -> str:
        return _SETTLE.get(underlying, underlying)

    # ---- 查询（不检查时刻；策略只经 MarketView 访问）----
    def days(self, a: date | None = None, b: date | None = None) -> list[date]:
        return [d for d in self._cal if (a is None or d >= a) and (b is None or d <= b)]

    def close(self, ticker: str, day: date) -> float | None:
        return self._close.get(ticker, {}).get(day)

    def history(self, ticker: str, upto: date) -> pl.DataFrame:
        return self._daily[ticker].filter(pl.col("date") <= upto)

    def eod_chain(self, sym: str, day: date) -> pl.DataFrame:
        return self._eod.get(sym, {}).get(day, pl.DataFrame(schema={c: t for c, t in zip(
            _CHAIN_COLS, (pl.Date, pl.Float64, pl.String, pl.Float64, pl.Float64))}))

    def minute_chain(self, sym: str, day: date, minute: time) -> pl.DataFrame | None:
        return self._snap.get(sym, {}).get((day, minute))

    def quotes(self, contracts, day: date, minute: time | None):
        """各合约在某一时刻（None = EOD）的 bid / ask 数组，缺的为 NaN。"""
        bid = np.full(len(contracts), np.nan)
        ask = np.full(len(contracts), np.nan)
        for sym in {c.underlying for c in contracts}:
            ch = self.eod_chain(sym, day) if minute is None else self.minute_chain(sym, day, minute)
            if ch is None or ch.is_empty():
                continue
            idx = {(e, k, r): (b, a) for e, k, r, b, a in ch.iter_rows()}
            for i, c in enumerate(contracts):
                if c.underlying == sym and (q := idx.get((c.expiration, c.strike, c.right))) is not None:
                    bid[i], ask[i] = q
        return bid, ask

    def minute_path(self, contracts, day: date, start: time, end: time):
        """[start, end] 内逐分钟的 bid / ask（腿 × 时刻），只含至少一条腿有报价的分钟。"""
        syms = {c.underlying for c in contracts}
        if len(syms) != 1:
            raise ValueError("minute_path needs contracts on one underlying")
        sym = syms.pop()
        keys = pl.DataFrame({"expiration": [c.expiration for c in contracts], "strike": [c.strike for c in contracts],
                             "right": [c.right for c in contracts], "leg": list(range(len(contracts)))})
        if self._raw is None:
            if sym not in self._mfull:
                return [], np.empty((len(contracts), 0)), np.empty((len(contracts), 0))
            src = self._mfull[sym].filter(pl.col("date") == day).lazy()
        else:
            src = self._raw(sym, day)
        q = (src.filter((pl.col("minute") >= start) & (pl.col("minute") <= end))
             .join(keys.lazy(), on=["expiration", "strike", "right"]).select("minute", "leg", "bid", "ask")
             .collect().sort("minute", "leg"))
        mins = q["minute"].unique().sort().to_list()
        pos = {m: j for j, m in enumerate(mins)}
        bid = np.full((len(contracts), len(mins)), np.nan)
        ask = np.full_like(bid, np.nan)
        for m, leg, b, a in q.iter_rows():
            bid[leg, pos[m]], ask[leg, pos[m]] = b, a
        return [datetime.combine(day, m) for m in mins], bid, ask


class MarketView:
    """策略在时刻 now 能看到的数据。"""

    def __init__(self, market: Market, now: datetime):
        self.market, self.now = market, now

    @property
    def today(self) -> date:
        return self.now.date()

    def _closed(self, day: date) -> bool:
        return day < self.today or (day == self.today and self.now.time() >= spec.MARKET_CLOSE)

    def _guard_day(self, day: date):
        if not self._closed(day):
            raise FutureDataError(f"{day} close not visible at {self.now}")

    def close(self, ticker: str, day: date) -> float | None:
        self._guard_day(day)
        return self.market.close(ticker, day)

    def history(self, ticker: str) -> pl.DataFrame:
        upto = self.today if self._closed(self.today) else self.today - timedelta(days=1)
        return self.market.history(ticker, upto)

    def eod_chain(self, sym: str, day: date | None = None) -> pl.DataFrame:
        day = day or self.today
        self._guard_day(day)
        return self.market.eod_chain(sym, day)

    def minute_chain(self, sym: str, minute: time, day: date | None = None) -> pl.DataFrame | None:
        day = day or self.today
        if datetime.combine(day, minute) > self.now:
            raise FutureDataError(f"{day} {minute} not visible at {self.now}")
        return self.market.minute_chain(sym, day, minute)

    def days(self, a=None, b=None) -> list[date]:
        return self.market.days(a, min(b or self.today, self.today))

    def calendar(self) -> list[date]:
        """交易日历（休市安排事先公布，可以看全）。"""
        return self.market.days()

    def quotes(self, contracts, minute: time | None = None):
        """各合约在 minute（None = 今天 EOD）的 bid / ask。"""
        if minute is None:
            self._guard_day(self.today)
        elif datetime.combine(self.today, minute) > self.now:
            raise FutureDataError(f"{minute} not visible at {self.now}")
        return self.market.quotes(contracts, self.today, minute)


# ---- 真实数据读取 ----
def _read_yf(ticker: str) -> pl.DataFrame:
    p = YF / f"{ticker.replace('^', '_')}.parquet"
    return pl.read_parquet(p).select("date", "open", "high", "low", "close")


def _quote_params(sym: str, minutes) -> dict:
    """在 data/extra 里找覆盖这些时刻、月份最多的 1 分钟报价文件组。"""
    best, n_best = None, 0
    pat = re.compile(rf"{sym}_quote_1m_(\d{{4}})-(\d{{4}})_dte(\d+)_\d{{6}}")
    groups: dict = {}
    for f in (THETA_EXTRA / sym).glob(f"{sym}_quote_1m_*.parquet"):
        if m := pat.match(f.name):
            groups.setdefault(m.groups(), 0)
            groups[m.groups()] += 1
    for (a, b, dte), n in groups.items():
        lo, hi = time(int(a[:2]), int(a[2:])), time(int(b[:2]), int(b[2:]))
        if all(lo <= x <= hi for x in minutes) and n > n_best:
            best, n_best = {"interval": "1m", "start": a, "end": b, "max_dte": int(dte)}, n
    return best


def _raw_minutes(sym: str, day: date) -> pl.LazyFrame:
    import thetadl
    p = _quote_params(sym, ())
    return thetadl.load_cached("option-quote", sym, p, day, day, cache=THETA_EXTRA, lazy=True).filter(pl.col("date") == day)


def asof_snapshot(raw: pl.LazyFrame, minutes) -> pl.DataFrame:
    """每个时刻取各合约当天截至该分钟的最后一笔有效报价（ask > 0 且 ask ≥ bid ≥ 0）。
    原始文件按 (date, minute, …) 排序，组内 last() 即时间上最后一笔。"""
    ok = raw.filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid")))
    keys = ["date", "expiration", "strike", "right"]
    parts = [ok.filter(pl.col("minute") <= m).sort("minute").group_by(keys).agg(pl.col("bid").last(), pl.col("ask").last())
             .with_columns(pl.lit(m).alias("minute")) for m in sorted(minutes)]
    return pl.concat(parts).select("date", "minute", *_CHAIN_COLS).collect()


def _minute_snapshots(sym: str, minutes, start: date, end: date) -> pl.DataFrame:
    """按月缓存：某标的在指定时刻的整条链。原始文件比缓存新就重建。"""
    import thetadl
    p = _quote_params(sym, minutes)
    if p is None:
        return pl.DataFrame(schema={"date": pl.Date, "minute": pl.Time, **{c: t for c, t in zip(
            _CHAIN_COLS, (pl.Date, pl.Float64, pl.String, pl.Float64, pl.Float64))}})
    tag = "-".join(f"{m:%H%M}" for m in sorted(minutes))
    out_dir = CACHE / "minute"
    out_dir.mkdir(parents=True, exist_ok=True)
    parts, a = [], start.replace(day=1)
    while a <= end:
        z = _month_end(a)
        raws = list((THETA_EXTRA / sym).glob(f"{sym}_quote_1m_{p['start']}-{p['end']}_dte{p['max_dte']}_{a:%Y%m}*.parquet"))
        if raws:
            f = out_dir / f"{sym}_{tag}_{a:%Y%m}.parquet"
            if not f.exists() or f.stat().st_mtime < max(r.stat().st_mtime for r in raws):
                days = [a + timedelta(days=i) for i in range((z - a).days + 1) if (a + timedelta(days=i)).weekday() < 5]
                q = pl.concat([asof_snapshot(thetadl.load_cached("option-quote", sym, p, d, d, cache=THETA_EXTRA, lazy=True)
                                             .filter((pl.col("date") == d) & (pl.col("minute") <= max(minutes))), minutes)
                               for d in days])
                tmp = f.with_suffix(".tmp")
                q.write_parquet(tmp)
                tmp.replace(f)
            parts.append(pl.scan_parquet(f).filter((pl.col("date") >= start) & (pl.col("date") <= end)))
        a = z + timedelta(days=1)
    return pl.concat(parts).collect() if parts else _minute_snapshots(sym, (), start, end)
