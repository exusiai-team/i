"""只读数据层：交易日、标的与指数日线、期权 EOD 链、分钟链与分钟路径（IB2/AGENTS.md 四"数据""可执行"）。
  数据覆盖从 data/ 动态读，不写死起止；只读，不联网，不写 data/。
  分钟快照（策略声明要的几个时刻的整条链）按 (标的, 时刻, 月) 缓存到 scripts/_cache/minute/；派生缓存（快照、EOD 链、配腿）
  按原始文件的内容指纹判断失效：内容变了自动重建，只改修改时间（HF 下载、同步）不重建。
  MarketView(now) 是给策略的视图：只能看到 now 以前的数据，越界抛 FutureDataError。
  EOD 盘口与日线收盘在 spec.MARKET_CLOSE 起可见。"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

from scripts import spec

IB2 = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(IB2 / "download"))
from paths import THETA, THETA_EXTRA, YF  # noqa: E402
import hive  # noqa: E402

CACHE = IB2 / "scripts" / "_cache"
CAL_TICKER = "^GSPC"
_SETTLE = {"RUTW": "^RUT", "SPXW": "^GSPC", "MRUT": "^RUT/10", "XSP": "^GSPC/10"}     # "<TICKER>/<k>" = 日线 ÷ k
_CHAIN_COLS = ["expiration", "strike", "right", "bid", "ask"]
_SNAP_ORDER = ["date", "minute", "expiration", "strike", "right"]
SNAP_MONTHS_PER_PROC = 36  # 分钟快照要建多个月时，每个子进程建几个月就退出（见 _build_snapshots）
SNAP_VERSION = 3           # 分钟快照的格式版本，进文件名；2 = 按 _SNAP_ORDER 排序（1 的行序随哈希变），3 = 一个时刻一个文件、名字带内容哈希
_LEG_ORDER = ["expiration", "strike", "right", "minute"]     # _leg_rows 的行序（(合约, 分钟) 唯一）
EOD_VERSION = 1             # EOD 链缓存的格式版本，进文件名（_eod_chain）；改了这里的读法或 thetadl 的研究视图就加 1
QUOTE_MEMO = 200_000        # quotes 进程内 memo 的条数上限（一条约 200 B）
PATH_MEMO = 20000          # minute_path 进程内 memo 的条数上限（一条是几条腿 × 几十分钟，约几 KB）
LEGS_VERSION = 2           # _day_leg_rows 落盘结果的格式版本，进键；改了 _leg_rows 的输出或读法就加 1（2 = 直接读原始月文件）
_LEGS_DTYPE = np.dtype([("m", np.int64), ("leg", np.int64), ("bid", np.float64), ("ask", np.float64)])
RIGHT = pl.Enum(["C", "P"])     # 链的 right 列：Enum 每行 1–4 字节，String 约 16 字节（全段 1700 万行差 200 MB 以上）；== "C" / "P" 照常用
_EMPTY_CHAIN = pl.DataFrame(schema=dict(zip(_CHAIN_COLS, (pl.Date, pl.Float64, RIGHT, pl.Float64, pl.Float64))))


class FutureDataError(LookupError):
    """策略试图读取决策时刻之后的数据。"""


@dataclass(frozen=True)
class Need:
    eod_max_dte: int = 14
    minutes: tuple[time, ...] = ()
    raw_dte: int = 50                     # 读哪组原始 option-eod 文件（文件名里的 dte；文件覆盖 ≥ 这个 dte 的也算）
    extra: tuple[str, ...] = ()           # EOD 链另要的原始列（如 "volume"），跟在标准列后面
    eod_minute: time | None = None        # 给了就不读 option-eod，EOD 链 = 当天这一分钟的分钟快照（ThetaData EOD 快照收盘后没有报价的合约用，如 MRUT）


# 标的拆股：(生效日, 比例)。yfinance 日线的收盘已按拆股调整，生效日以前 × 比例还原成当时的真实成交价（与期权行权价一致）。
SPLITS = {"SOXL": ((date(2021, 3, 2), 15),), "SOXX": ((date(2024, 3, 7), 3),), "XLE": ((date(2025, 12, 5), 2),)}


def _month_end(a: date) -> date:
    return (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


_EPOCH = date(1970, 1, 1)


def day_number(d: date) -> int:
    """日期 → 距 1970-01-01 的天数（chain_arrays 的 expiration 列用这个）。"""
    return (d - _EPOCH).days


def from_day_number(n) -> date:
    return _EPOCH + timedelta(days=int(n))


class _Chains:
    """一个标的的全部链：一张表 + 键 → (起点, 行数)，取某天 / 某分钟的链是零拷贝切片。
    代替 partition_by 成上万个小帧（全段 1.3 万个，多占 1.1 GB 且删掉输入也不还）。
    同一键的行本来就连续时不动（分钟快照按键排序、EOD 原始文件按日期）；不连续才按键稳定排序。
    每条链内部的行序与 partition_by(maintain_order=True) 相同。"""

    def __init__(self, df: pl.DataFrame, keys: list[str]):
        cols = _CHAIN_COLS + [c for c in df.columns if c not in keys and c not in _CHAIN_COLS]     # 标准列 + Need.extra
        df = df.select(*keys, *cols).with_columns(pl.col("right").cast(RIGHT))     # load 里已转；手写小表在这里转
        runs = self._runs(df, keys)
        if runs["value"].is_duplicated().any():                  # 同一键分成了几段：按键稳定排序
            df = df.sort(keys, maintain_order=True)
            runs = self._runs(df, keys)
        v = runs["value"].struct.unnest()
        ks = v[keys[0]].to_list() if len(keys) == 1 else list(zip(*(v[k].to_list() for k in keys)))
        n = runs["len"]
        self.at = dict(zip(ks, zip((n.cum_sum() - n).to_list(), n.to_list())))
        self.df = df.select(cols).rechunk()      # 单块：float 列转 numpy 零拷贝（多块时 to_numpy 整列拷贝，全段约多 0.5 GB）
        self._np: dict = {}              # 列名 → 整列 numpy（第一次用时转一次），各链取视图

    @staticmethod
    def _runs(df: pl.DataFrame, keys: list[str]) -> pl.DataFrame:
        """键的游程（len, value），一遍扫描；之后的判断只在几千行的游程表上做，不在整表上 n_unique / group_by。"""
        return df.select(pl.struct(keys).rle().alias("r")).unnest("r")

    def get(self, key, default=None):
        s = self.at.get(key)
        return default if s is None else self.df.slice(*s)

    def _col(self, name: str) -> np.ndarray:
        if name not in self._np:
            c = self.df[name]
            if name == "right":
                self._np[name] = (c == "C").to_numpy()
            elif name == "expiration":
                self._np[name] = c.to_physical().to_numpy()       # Date 的物理存储：距 1970-01-01 的天数（int32，零拷贝）
            else:
                self._np[name] = c.to_numpy()
        return self._np[name]

    def arrays(self, key, cols=("expiration", "strike", "right", "bid", "ask")):
        """某条链的 numpy 列（零拷贝视图，行序同 get；expiration 给 day_number 天数，right 给"是否 call"），没有这条链为 None。
        整列只转一次：evaluate 的十几遍回测反复查同一批链，按链转换（早先的 _chain_arrays memo 只留 32 条）每遍都要重做。"""
        s = self.at.get(key)
        if s is None:
            return None
        a, n = s
        return tuple(self._col(c)[a:a + n] for c in cols)


_NO_QUOTE = (np.nan, np.nan)


def _quote(arr, c) -> tuple:
    """链（chain_arrays）上合约 c 的 (bid, ask)；没有为 NaN。重复键取最后一行。
    先只比行权价（一遍整列比较），再在命中的几行里核对到期与方向：与三列都整列比较再求与的结果相同，快约 3 倍，
    也不用另存一列合约键（全段约 135 MB）。"""
    if arr is None:
        return _NO_QUOTE
    exp, strike, call, b, a = arr
    hit = np.flatnonzero(strike == c.strike)
    if len(hit):
        hit = hit[(exp[hit] == day_number(c.expiration)) & (call[hit] == (c.right == "C"))]
    return (b[hit[-1]], a[hit[-1]]) if len(hit) else _NO_QUOTE


def _ns(t: time) -> int:
    """时刻 → 当天零点起的纳秒（polars Time 的物理存储）。"""
    return (((t.hour * 60 + t.minute) * 60 + t.second) * 1_000_000 + t.microsecond) * 1000


def _leg_rows(src: pl.LazyFrame, contracts) -> tuple:
    """src 里这几条腿的报价：(分钟纳秒, 腿序号, bid, ask) 四个 numpy 数组（只读），按 _LEG_ORDER 排序。
    先按腿的到期 / 行权价过滤（行权价是原始列，条件下推到读文件，研究视图只算命中的几百行），再按完整的键配腿（行内表达式，
    不逐行 Python）；(合约, 分钟) 唯一，结果与按键 join 相同。同一合约重复出现时取最后一条腿，与早先的 dict 一致。"""
    idx = pl.lit(None, pl.Int64)
    for i, c in enumerate(contracts):                    # 后面的腿包在外层，先匹配
        idx = pl.when((pl.col("expiration") == c.expiration) & (pl.col("strike") == c.strike)
                      & (pl.col("right") == c.right)).then(pl.lit(i, pl.Int64)).otherwise(idx)
    q = (src.filter(pl.col("expiration").is_in(list({c.expiration for c in contracts}))
                    & pl.col("strike").is_in(list({c.strike for c in contracts})))
         .with_columns(idx.alias("leg")).drop_nulls("leg").sort(_LEG_ORDER)
         .select(pl.col("minute").to_physical(), "leg", "bid", "ask").collect())
    out = tuple(q[c].to_numpy() for c in ("minute", "leg", "bid", "ask"))
    for a in out:
        a.flags.writeable = False
    return out


def _path_matrix(day: date, n: int, mm, li, bb, aa):
    """(分钟纳秒, 腿序号, bid, ask) → (时刻列表, bid[腿, 时刻], ask[腿, 时刻])，只含至少一条腿有报价的分钟。"""
    u = np.unique(mm)
    pos = np.searchsorted(u, mm)
    bid = np.full((n, len(u)), np.nan)
    ask = np.full_like(bid, np.nan)
    bid[li, pos], ask[li, pos] = bb, aa
    times = []
    for x in u.tolist():
        s, ns = divmod(x, 1_000_000_000)
        times.append(datetime.combine(day, time(s // 3600, s // 60 % 60, s % 60, ns // 1000)))
    return times, bid, ask


class Market:
    def __init__(self, daily: dict, eod: dict, minute_snap: dict, minute_raw=None):
        self._daily = {k: v.sort("date") for k, v in daily.items()}
        self._dates = {k: v["date"].to_list() for k, v in self._daily.items()}
        self._close = {k: dict(zip(self._dates[k], v["close"].to_list())) for k, v in self._daily.items()}
        self._close_np = {k: v["close"].to_numpy() for k, v in self._daily.items()}
        self._eod = {s: _Chains(df, ["date"]) for s, df in eod.items()}
        self._snap = {s: _Chains(df, ["date", "minute"]) for s, df in minute_snap.items()}
        self._raw = minute_raw           # (sym, day) -> LazyFrame 原始分钟报价；测试里为 None 时用 minute_snap
        self._mfull = minute_snap if minute_raw is None else {}
        self._cal = sorted(self._close.get(CAL_TICKER, {}))
        self.memo: dict = {}             # MarketView.cached 的存处：(时刻, 键…) → 策略的派生量，跨回测复用
        self._paths: dict = {}           # minute_path 的 memo
        self._day_paths: dict = {}       # _minute_path 读原始缓存的 memo：(腿, 天, 文件组) → 当天整段
        self._quotes: dict = {}          # quotes 的 memo：(合约, 天, 时刻) → (bid, ask)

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
        daily = {t: _read_daily(t) for t in names}
        # 各标的缺的快照月先汇总，一个进程池建完（子进程启动是固定开销，见 _build_snapshots），再逐个读
        plans = {(s, ms): _snapshot_plan(s, ms, start, end)
                 for s, n in needs.items() for ms in ((n.eod_minute,) if n.eod_minute is not None else (), n.minutes) if ms}
        _build_snapshots([t for _, todo in plans.values() for t in todo])
        eod = {}
        for s, n in needs.items():
            if n.eod_minute is not None:
                snap = _read_snapshots(plans[s, (n.eod_minute,)][0], start, end)
                eod[s] = _eod_from_minute(snap, n.eod_minute, n.eod_max_dte).rechunk()
                continue
            eod[s] = _eod_chain(s, n, start, end)
        snap = {s: _read_snapshots(plans[s, n.minutes][0], start, end) for s, n in needs.items() if n.minutes}
        m = cls(daily, eod, snap, minute_raw=_raw_day)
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
        """date ≤ upto 的日线：按已排序的日期二分后切片（零拷贝），不对整表 filter。"""
        return self._daily[ticker].slice(0, bisect_right(self._dates[ticker], upto))

    def closes(self, ticker: str, upto: date) -> np.ndarray:
        """date ≤ upto 的收盘价（numpy 视图，= history(...)["close"].to_numpy()）：回调里每天算已实现波动时不走 polars（每次约 20 µs）。"""
        return self._close_np[ticker][:bisect_right(self._dates[ticker], upto)]

    def eod_chain(self, sym: str, day: date) -> pl.DataFrame:
        c = self._eod.get(sym)
        return c.get(day, _EMPTY_CHAIN) if c else _EMPTY_CHAIN

    def minute_chain(self, sym: str, day: date, minute: time) -> pl.DataFrame | None:
        c = self._snap.get(sym)
        return c.get((day, minute)) if c else None

    def quotes(self, contracts, day: date, minute: time | None):
        """各合约在某一时刻（None = EOD）的 bid / ask 数组，缺的为 NaN。
        按 (合约, 天, 时刻) memo（上限 QUOTE_MEMO 条，满了清空）：盯市、平仓、下单反复查同一批合约，
        evaluate VS15 对 VS1 共 1 万次调用只落在 1600 条链上（#107 记录 7）。"""
        bid = np.full(len(contracts), np.nan)
        ask = np.full(len(contracts), np.nan)
        memo, arrs = self._quotes, {}
        if len(memo) >= QUOTE_MEMO:
            memo.clear()
        for i, c in enumerate(contracts):
            k = (c, day, minute)
            v = memo.get(k)
            if v is None:
                if c.underlying not in arrs:
                    arrs[c.underlying] = self.chain_arrays(c.underlying, day, minute)
                v = memo[k] = _quote(arrs[c.underlying], c)
            bid[i], ask[i] = v
        return bid, ask

    def chain_arrays(self, sym: str, day: date, minute: time | None,
                     cols=("expiration", "strike", "right", "bid", "ask")):
        """某条链（minute = None 为 EOD）的 numpy 列视图，行序同 eod_chain / minute_chain；right 给"是否 call"。没有为 None。"""
        c = (self._eod if minute is None else self._snap).get(sym)
        return c.arrays(day if minute is None else (day, minute), cols) if c else None

    def minute_path(self, contracts, day: date, start: time, end: time):
        """[start, end] 内逐分钟的 bid / ask（腿 × 时刻），只含至少一条腿有报价的分钟。返回的数组只读。
        按 (腿, 天, 时段) memo（上限 PATH_MEMO 条，满了清空）：evaluate 的 FULL / OOS / $1M 与新方案 / 对照会反复查同一单（#107 记录 6）。"""
        k = (tuple(contracts), day, start, end)
        hit = self._paths.get(k)
        if hit is None:
            if len(self._paths) >= PATH_MEMO:
                self._paths.clear()
            times, bid, ask = self._minute_path(contracts, day, start, end)
            bid.flags.writeable = ask.flags.writeable = False
            hit = self._paths[k] = (tuple(times), bid, ask)
        return list(hit[0]), hit[1], hit[2]

    def _minute_path(self, contracts, day: date, start: time, end: time):
        syms = {c.underlying for c in contracts}
        if len(syms) != 1:
            raise ValueError("minute_path needs contracts on one underlying")
        sym = syms.pop()
        if self._raw is None:
            if sym not in self._mfull:
                return [], np.empty((len(contracts), 0)), np.empty((len(contracts), 0))
            src = self._mfull[sym].filter(pl.col("date") == day).lazy()
        else:
            # 同一单当天的整段报价按 (腿, 天, 文件组) memo，不同时段（限价 13:30–13:59、停损 13:30–15:00、到期日 15:50–15:59）
            # 在内存里切：bitcheck 一个子进程 30 个变体 × 3 遍，读文件 1318 次 → 992 次（每次约 2.5 ms，#107 记录 9）
            p = _raw_params(sym, (start, end))
            k = (tuple(contracts), day, tuple(sorted(p.items())) if p else None)
            day_rows = self._day_paths.get(k)
            if day_rows is None:
                if len(self._day_paths) >= PATH_MEMO:
                    self._day_paths.clear()
                day_rows = self._day_paths[k] = (_day_leg_rows(sym, day, (start, end), contracts) if self._raw is _raw_day
                                                 else _leg_rows(self._raw(sym, day, (start, end)), contracts))
            mm, li, bb, aa = day_rows
            sel = (mm >= _ns(start)) & (mm <= _ns(end))
            return _path_matrix(day, len(contracts), mm[sel], li[sel], bb[sel], aa[sel])
        mm, li, bb, aa = _leg_rows(src.filter((pl.col("minute") >= start) & (pl.col("minute") <= end)), contracts)
        return _path_matrix(day, len(contracts), mm, li, bb, aa)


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

    def history(self, ticker: str, upto: date | None = None) -> pl.DataFrame:
        """此刻已收盘的日线；给 upto 时再截到 date ≤ upto（不要在返回的帧上再 filter 日期，按日期二分已经做了）。"""
        vis = self.today if self._closed(self.today) else self.today - timedelta(days=1)
        return self.market.history(ticker, vis if upto is None else min(upto, vis))

    def closes(self, ticker: str, upto: date | None = None) -> np.ndarray:
        """= history(ticker, upto)["close"].to_numpy()，不经 polars；返回共享视图，不要原地改。"""
        vis = self.today if self._closed(self.today) else self.today - timedelta(days=1)
        return self.market.closes(ticker, vis if upto is None else min(upto, vis))

    def eod_chain(self, sym: str, day: date | None = None) -> pl.DataFrame:
        day = day or self.today
        self._guard_day(day)
        return self.market.eod_chain(sym, day)

    def minute_chain(self, sym: str, minute: time, day: date | None = None) -> pl.DataFrame | None:
        day = day or self.today
        if datetime.combine(day, minute) > self.now:
            raise FutureDataError(f"{day} {minute} not visible at {self.now}")
        return self.market.minute_chain(sym, day, minute)

    def chain_arrays(self, sym: str, minute: time | None = None, cols=("expiration", "strike", "right", "bid", "ask")):
        """今天 minute（None = EOD）那条链的 numpy 列视图（right 给"是否 call"），没有为 None。
        回调里要在链上做计算时用它，省掉 polars 的 filter / 取列（每次约 0.1 ms 固定开销）；返回的是共享视图，不要原地改。"""
        if minute is None:
            self._guard_day(self.today)
        elif datetime.combine(self.today, minute) > self.now:
            raise FutureDataError(f"{minute} not visible at {self.now}")
        return self.market.chain_arrays(sym, self.today, minute, cols)

    def days(self, a=None, b=None) -> list[date]:
        return self.market.days(a, min(b or self.today, self.today))

    def cached(self, key: tuple, fn):
        """同一时刻、同一键的派生量在多次回测之间复用（FULL / OOS / $1M、新方案与对照共用一个 Market）。
        键自动带上 now：算出来的值只会在同一时刻再被取到，不会把未来的信息带回过去。
        fn 只能读本视图看得到的行情，不能依赖账户、权益、持仓或策略的可变状态（那些每次回测不同）；
        key 第一项写策略模块名（如 "weekday.pick"），免得不同策略撞键。返回值共享，不要原地改。"""
        k = (self.now, *key)
        memo = self.market.memo
        if k not in memo:
            memo[k] = fn()
        return memo[k]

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
def _read_daily(ticker: str, yf: Path = YF, splits: dict = SPLITS) -> pl.DataFrame:
    """yfinance 日线（download/yfdata.py 的 yf_daily）；没有时读不复权日线 raw_<T>（yfraw，没有 high 列），
    拆股生效日以前的价格 × 比例。SOXL 2023-06 起与 ThetaData 股票 EOD 逐日一致（ThetaData 更早的股票历史要 STANDARD 订阅）。
    "<TICKER>/<k>"：TICKER 的日线 OHLC 都 ÷ k（迷你指数期权的结算价，如 MRUT = ^RUT / 10）。"""
    if "/" in ticker:
        base, k = ticker.rsplit("/", 1)
        return _read_daily(base, yf, splits).with_columns(pl.col(c) / float(k) for c in ("open", "high", "low", "close"))
    p = yf / f"{ticker.replace('^', '_')}.parquet"
    if p.exists():
        return pl.read_parquet(p).select("date", "open", "high", "low", "close")
    df = pl.read_parquet(yf / f"raw_{ticker}.parquet").with_columns(pl.lit(None, pl.Float64).alias("high"))
    k = pl.lit(1.0)
    for d, r in splits.get(ticker, ()):
        k = pl.when(pl.col("date") < d).then(k * r).otherwise(k)
    return df.select("date", *(pl.col(c) * k for c in ("open", "high", "low", "close")))


def _eod_fingerprint(sym: str, start: date | None = None, end: date | None = None) -> tuple:
    """该标的原始 EOD 文件（两个原始目录与 data/extra 的 hive option_eod 分区里名字带 eod 的 parquet / .nodata / 水位）的
    (名字, 内容指纹)：下载、续传、改写都会变，只改修改时间（HF 下载、同步）不变。同名文件（hive 里是旧路径的硬链接）只记一次。
    hive 分区只列与 [start, end] 相交的月（窗口外的文件不影响结果）。列的是超集（不按 load_cached 实际读哪几个剪），
    因为挑来源要读每个文件的 schema（_is_raw，约 0.6 ms 一个），热跑也要付；指纹只读 footer（约 40 µs）。"""
    import thetadl
    out = {}
    for d in (THETA / sym, THETA_EXTRA / sym, *hive.dirs("option_eod", sym, THETA_EXTRA.parents[1], start, end)):
        if d.is_dir():
            for e in os.scandir(d):
                if "eod" in e.name and e.name not in out:
                    out[e.name] = thetadl.fingerprint(Path(e.path))
    return tuple(sorted(out.items()))


def _eod_chain(sym: str, n: Need, start: date, end: date) -> pl.DataFrame:
    """[start, end] 的 EOD 链（date + _CHAIN_COLS + Need.extra，行序同原始文件），单块。
    按 (标的, raw_dte, eod_max_dte, 附加列, 窗口, 原始文件的内容指纹) 缓存到 scripts/_cache/eod/：每次都从 zstd-19 原始文件现解码、
    把字符串列转成日期要 0.3–0.7 s（VS15 + VS1 的 IWM / SPY），缓存命中读一个 lz4 文件约 0.05 s（#107 记录 4）。
    原始文件内容有变就重建；只改修改时间（HF 下载、同步、touch）不重建（_eod_fingerprint，#114）。
    几十个月文件的 concat 用内存引擎：各文件并行读、各自下推；polars 2.0 默认的流式引擎在这里慢 6–10 倍（RUTW 全段 0.34 s → 2.7 s，2026-10-15）。"""
    import thetadl
    key = repr((EOD_VERSION, sym, n.raw_dte, n.eod_max_dte, n.extra, start, end, _eod_fingerprint(sym, start, end)))
    head = f"{sym}_dte{n.raw_dte}-{n.eod_max_dte}_{start:%Y%m%d}-{end:%Y%m%d}_v{EOD_VERSION}_"
    f = CACHE / "eod" / f"{head}{hashlib.sha1(key.encode()).hexdigest()[:16]}.parquet"
    if f.exists():
        return pl.read_parquet(f).rechunk()
    q = (thetadl.load_cached("option-eod", sym, {"max_dte": n.raw_dte}, start, end, lazy=True)
         .filter((pl.col("date") >= start) & (pl.col("date") <= end)
                 & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= n.eod_max_dte))
         .select("date", *_CHAIN_COLS, *n.extra).with_columns(pl.col("right").cast(RIGHT)))
    df = q.collect(engine="in-memory").rechunk()        # 单块（见 _Chains）；多块的那份随即释放
    f.parent.mkdir(parents=True, exist_ok=True)
    for old in f.parent.glob(f"{head}*.parquet"):        # 同一键的旧指纹作废
        old.unlink(missing_ok=True)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")      # 多进程（bitcheck）同时建同一键：各写各的临时文件
    df.write_parquet(tmp, compression="lz4")
    try:
        tmp.replace(f)
    except PermissionError:                              # Windows：别的进程正写 / 读同一键，内容相同
        tmp.unlink(missing_ok=True)
    return df


def _eod_from_minute(snap: pl.DataFrame, minute: time, max_dte: int) -> pl.DataFrame:
    """分钟快照里 minute 那一刻的链当 EOD 链（列同 option-eod 读出的标准列），到期截到 max_dte 天。"""
    return (snap.filter((pl.col("minute") == minute) & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= max_dte))
            .select("date", *_CHAIN_COLS))


@lru_cache(maxsize=None)
def _quote_paths(root: Path, sym: str) -> dict:
    """某标的的 1 分钟报价原始文件：文件名 → 路径（root/<SYM>/ 与 data/extra 的 hive option_quote_1m 分区；
    hive 里是同名硬链接，同名只留一个）。每个进程列一次目录：minute_path 每单都要挑文件组，逐单 glob 约占回测的 15%。
    只缓存文件名；原始文件内容是否更新仍逐次看（_day_leg_rows、_snapshot_plan 的内容指纹）。"""
    out = {}
    for d in (root / sym, *hive.dirs("option_quote_1m", sym, root.parents[1])):
        for f in d.glob(f"{sym}_quote_1m_*.parquet"):
            out.setdefault(f.name, f)
    return dict(sorted(out.items()))


def _quote_files(root: Path, sym: str) -> tuple:
    return tuple(_quote_paths(root, sym))


def _quote_params(sym: str, minutes) -> dict:
    """在 data/extra 里找覆盖这些时刻、月份最多的 1 分钟报价文件组。返回值共享，不要原地改。"""
    return _quote_params_in(THETA_EXTRA, sym, tuple(minutes))


@lru_cache(maxsize=None)
def _quote_params_in(root: Path, sym: str, minutes: tuple) -> dict:
    """只取决于 _quote_paths 的文件名（每个进程列一次），按 (根, 标的, 时刻) memo：minute_path 每单调两次，
    每次把几百个文件名过一遍正则（QQQW 一遍回测约 0.09 s，#114）。"""
    best, n_best = None, 0
    pat = re.compile(rf"{sym}_quote_1m_(\d{{4}})-(\d{{4}})_dte(\d+)_\d{{6}}")
    groups: dict = {}
    for name in _quote_files(root, sym):
        if m := pat.match(name):
            groups.setdefault(m.groups(), 0)
            groups[m.groups()] += 1
    for (a, b, dte), n in groups.items():
        lo, hi = time(int(a[:2]), int(a[2:])), time(int(b[:2]), int(b[2:]))
        if all(lo <= x <= hi for x in minutes) and n > n_best:
            best, n_best = {"interval": "1m", "start": a, "end": b, "max_dte": int(dte)}, n
    return best


def _raw_params(sym: str, window=()) -> dict | None:
    """minute_path 读哪组原始文件：月份最多的那组；它盖不住 window（如 RUTW 只有尾盘的那组配上午的时段）才改挑盖得住的。"""
    p = _quote_params(sym, ())
    if p is None or not window:
        return p
    lo, hi = time(int(p["start"][:2]), int(p["start"][2:])), time(int(p["end"][:2]), int(p["end"][2:]))
    return p if all(lo <= x <= hi for x in window) else (_quote_params(sym, window) or p)


def _raw_files(sym: str, day: date, p: dict | None) -> list[Path]:
    """文件组 p 里覆盖 day 那个月的原始文件（完整月或 _partial）。"""
    if not p:
        return []
    head = f"{sym}_quote_1m_{p['start']}-{p['end']}_dte{p['max_dte']}_{day:%Y%m}"
    return [f for n, f in _quote_paths(THETA_EXTRA, sym).items() if n.startswith(head)]


def _day_leg_rows(sym: str, day: date, window, contracts) -> tuple:
    """= _leg_rows(_raw_day(sym, day, window), contracts)，结果按 (腿, 天, 文件组, 原始文件指纹) 落盘到 scripts/_cache/legs/。
    一单的结果只取决于数据，而每次 run / evaluate / bitcheck 查的都是同一批单：IWMWG60 一遍回测 162 单落在 162 天上，
    进程内 memo 一次也命不中。落盘后命中只读一个几 KB 的 .npy（约 0.1 ms）；没命中直接对原始月文件按腿读（约 8 ms，见 _raw_day）。
    原始文件内容一变指纹就变，旧结果不再命中（#107 第 2 轮）；只改修改时间不算变（thetadl.fingerprint，#114）。"""
    import thetadl
    p = _raw_params(sym, window)
    raws = _raw_files(sym, day, p)
    if not raws:
        return _leg_rows(_raw_day(sym, day, window), contracts)
    fp = tuple((r.name, thetadl.fingerprint(r)) for r in raws)
    key = repr((LEGS_VERSION, sym, day, tuple(sorted(p.items())),
                tuple((c.expiration, c.strike, c.right) for c in contracts), fp))
    f = CACHE / "legs" / sym / f"{day:%Y%m%d}" / f"{hashlib.sha1(key.encode()).hexdigest()[:20]}.npy"
    try:
        a = np.load(f)
    except FileNotFoundError:
        mm, li, bb, aa = _leg_rows(_raw_day(sym, day, window), contracts)
        a = np.empty(len(mm), _LEGS_DTYPE)
        a["m"], a["leg"], a["bid"], a["ask"] = mm, li, bb, aa
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")
        with open(tmp, "wb") as fh:
            np.save(fh, a)
        try:
            tmp.replace(f)
        except PermissionError:                          # Windows：别的进程正写 / 读同一键，内容相同
            tmp.unlink(missing_ok=True)
    a.flags.writeable = False
    return a["m"], a["leg"], a["bid"], a["ask"]


def _raw_day(sym: str, day: date, window=()) -> pl.LazyFrame:
    """minute_path 用的当天原始分钟报价（研究视图，惰性；文件组按 _raw_params 挑）。不另建按天缓存：
    日期界写进原始时间列、腿的行权价是原始列，两者都下推到读文件，研究视图（时区、到期日解析）只算命中的几百行。
    2026-10-22 实测 QQQ 一天 87.5 万行、两条腿：直接读 8 ms；早先先建按天缓存（解码整天、排序、写 4096 行一组的 parquet）
    要 88 ms，QQQW 冷回测 265 天占 24 s，缓存还占 3.2 MB 一天（QQQW 只用 15:50–16:00，是全天的 2.8%）。"""
    import thetadl
    p = _raw_params(sym, window)
    return thetadl.load_cached("option-quote", sym, p, day, day, cache=THETA_EXTRA, lazy=True).filter(pl.col("date") == day)


def asof_snapshot(raw: pl.LazyFrame, minutes) -> pl.DataFrame:
    return asof_snapshot_lazy(raw, minutes).collect()


def asof_snapshot_lazy(raw: pl.LazyFrame, minutes) -> pl.LazyFrame:
    """每个时刻取各合约当天截至该分钟的最后一笔有效报价（ask > 0 且 ask ≥ bid ≥ 0）。
    单遍：每行归到"第一个 ≥ 它的时刻"桶 b，(合约, 桶) 用 max_by 取 minute 最大的一行（(合约, 分钟) 唯一，即时间上最后一笔；
    max_by 走流式快速路径，get(arg_max) / sort_by().last() 会退回整表物化），再把每桶的报价铺到该合约下一个有报价的桶之前。
    早先每个时刻各 filter → sort → group_by 一遍，SPY 一月 4.9 s / 2.6 GB，现在 1.5 s / 1.7 GB（_minute_snapshots，逐值相同）。
    结果按 _SNAP_ORDER 排序：group_by 的输出行序随哈希变，不排的话同一个月建两次行序不同，
    而策略（如平价远期的并列）可能依赖链的行序，回测就不可复现。"""
    ms = sorted(minutes)
    keys = ["date", "expiration", "strike", "right"]
    b = pl.when(pl.col("minute") <= ms[0]).then(0)
    for j, m in enumerate(ms[1:], 1):
        b = b.when(pl.col("minute") <= m).then(j)
    ok = (raw.filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid")) & (pl.col("minute") <= ms[-1]))
          .with_columns(b.cast(pl.Int64).alias("b")))
    last = ok.group_by(*keys, "b").agg(pl.col("bid", "ask").max_by("minute"))
    return (last.sort(*keys, "b")
            .with_columns(pl.col("b").shift(-1, fill_value=len(ms)).over(keys).alias("nb"))
            .with_columns(pl.int_ranges("b", "nb").alias("j")).explode("j", empty_as_null=False)     # nb > b，没有空列表
            .with_columns(pl.col("j").replace_strict(list(range(len(ms))), ms, return_dtype=pl.Time).alias("minute"))
            .select("date", "minute", *_CHAIN_COLS).sort(_SNAP_ORDER))


def _snapshot_month(sym: str, p: dict, minutes: tuple, a: date, z: date, files: tuple) -> None:
    """建一个月 [a, z] 在 minutes 各时刻的分钟快照，时刻 minutes[i] 写到 files[i]，同一 (标的, 时刻, 月) 的旧哈希文件删掉
    （_minute_snapshots 用；可在子进程里跑，所以只用参数，不读模块里可改的全局）。"""
    import thetadl
    # 月界经 load_cached 写进原始时间列才能下推到读文件；不要整段读一次再按派生的 date 列过滤
    # （推不下去，实测每月都读整段：SPY 一月 57 s、峰值 22 GB）
    raw = thetadl.load_cached("option-quote", sym, p, a, z, cache=THETA_EXTRA, lazy=True).filter(pl.col("minute") <= max(minutes))
    df = asof_snapshot_lazy(raw, minutes).collect(engine="streaming")
    for m, f in zip(minutes, files):
        for old in f.parent.glob(f"{f.name.rsplit('_', 1)[0]}_*.parquet"):
            if old.name != f.name:
                try:
                    old.unlink(missing_ok=True)
                except PermissionError:                  # Windows：别的进程正读着，留到下次
                    pass
        tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")  # 多进程（bitcheck）同时建同一月：各写各的临时文件
        df.filter(pl.col("minute") == m).write_parquet(tmp)       # 行序同 _SNAP_ORDER（单个时刻：日、到期、行权价、方向）
        try:
            tmp.replace(f)
        except PermissionError:                          # Windows：别的进程正写 / 读同一文件，内容相同
            tmp.unlink(missing_ok=True)


def _empty_snapshot() -> pl.DataFrame:
    return pl.DataFrame(schema={"date": pl.Date, "minute": pl.Time, **dict(zip(
        _CHAIN_COLS, (pl.Date, pl.Float64, pl.String, pl.Float64, pl.Float64)))})


def _snapshot_plan(sym: str, minutes, start: date, end: date) -> tuple[list[Path], list[tuple]]:
    """(要读的快照文件, 要建的 _snapshot_month 参数)。一个文件 = (标的, 时刻, 月)：
    as-of 快照里各时刻的结果互不相干（都是截至该分钟的最后一笔有效报价），按单个时刻存，时刻组合有重叠的策略共用文件，
    新加一个时刻只建这一个时刻；早先按整组时刻存，IWM 7 组、SPY 4 组时刻各把同一份原始月文件整月扫一遍（#114）。
    文件名带 (文件组, 该标的该月全部 1 分钟报价原始文件的内容指纹) 的哈希：原始文件内容一变就换名重建，只改修改时间（HF 下载、同步）不重建。
    指纹取该月各文件组的超集（load_cached 可能从别的组的超集文件读），不按 load_cached 实际读哪几个剪：挑来源要读每个文件的 schema
    （_is_raw，约 0.6 ms 一个），热跑 QQQW 要多约 0.35 s；指纹只读 footer（约 40 µs）。
    文件按 (月, 时刻) 排，各文件内按 (日, 合约) 排：(日, 时刻) 的行连续，_Chains 不用再排序，每条链内的行序同 _SNAP_ORDER。"""
    import thetadl
    p = _quote_params(sym, minutes)
    if p is None:
        return [], []
    out_dir = CACHE / "minute"
    out_dir.mkdir(parents=True, exist_ok=True)
    month = re.compile(r"_dte\d+_(\d{6})")
    by_month: dict = {}                                  # 年月 → 该月的原始文件（目录只列一次，见 _quote_paths）
    for name, f in _quote_paths(THETA_EXTRA, sym).items():
        if m := month.search(name):
            by_month.setdefault(m.group(1), []).append(f)
    group = tuple(sorted(p.items()))
    ms = sorted(set(minutes))
    files, todo, a = [], [], start.replace(day=1)
    while a <= end:
        z = _month_end(a)
        head = f"{sym}_quote_1m_{p['start']}-{p['end']}_dte{p['max_dte']}_{a:%Y%m}"
        raws = by_month.get(f"{a:%Y%m}", [])
        if any(r.name.startswith(head) for r in raws):
            fp = tuple((r.name, thetadl.fingerprint(r)) for r in raws)
            h = hashlib.sha1(repr((group, fp)).encode()).hexdigest()[:16]
            fs = [out_dir / f"{sym}_{m:%H%M}_v{SNAP_VERSION}_{a:%Y%m}_{h}.parquet" for m in ms]
            miss = [(m, f) for m, f in zip(ms, fs) if not f.exists()]
            if miss:
                todo.append((sym, p, tuple(m for m, _ in miss), a, z, tuple(f for _, f in miss)))
            files += fs
        a = z + timedelta(days=1)
    return files, todo


def _build_snapshots(todo: list[tuple]) -> None:
    """建 _snapshot_plan 给出的月（可以跨标的）。同一 (标的, 文件组, 月) 的几项合成一遍：一遍读原始月文件，建齐要的时刻。"""
    merged: dict = {}
    for sym, p, minutes, a, z, files in todo:
        k = (sym, tuple(sorted(p.items())), a)
        if k not in merged:
            merged[k] = [sym, p, {}, a, z]
        merged[k][2].update(zip(minutes, files))
    todo = [(sym, p, tuple(sorted(mf)), a, z, tuple(mf[m] for m in sorted(mf))) for sym, p, mf, a, z in merged.values()]
    if len(todo) == 1:                                   # 日常增量：只差一个月，进程内建，省掉子进程启动
        _snapshot_month(*todo[0])
    elif todo:
        # 多个月交给 spawn 的子进程，每个子进程建 SNAP_MONTHS_PER_PROC 个月就退出：polars 的分配器不把内存还给系统，
        # 单进程连续建几十个月 RSS 涨到 4.7 GB；子进程退出时全部归还，主进程不涨（#107 记录 10）。
        # 每个子进程启动约 0.25–0.35 s（导入 polars、thetadl，进程内 memo 也要重建），所以 load_market 把各标的缺的月汇总到一个进程池里建，
        # 一个子进程建 36 个月：2026-10-22 实测 SPY 全段 70 个月（4 个时刻）12 / 35 / 70 个月每进程 17.8 / 16.8 / 16.5 s，
        # 子进程峰值 3.0–3.5 / 3.5–3.8 / 3.6–4.3 GB（#114）。多开子进程不划算：IWM 4 个 × 6 个月 2.8 s 但合计峰值 7.9 GB（流式引擎本身已用满多核）。
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(1, mp_context=mp.get_context("spawn"), max_tasks_per_child=SNAP_MONTHS_PER_PROC) as ex:
            list(ex.map(_snapshot_month, *zip(*todo)))


def _read_snapshots(files: list[Path], start: date, end: date) -> pl.DataFrame:
    if not files:
        return _empty_snapshot()
    # 一个 scan_parquet 读全部文件：比几十个 scan 的 concat 快（2.0 流式 0.21 s → 0.04 s，内存引擎 0.06 → 0.04 s，SPY 全段）
    return (pl.scan_parquet(files).filter((pl.col("date") >= start) & (pl.col("date") <= end))
            .with_columns(pl.col("right").cast(RIGHT)).collect().rechunk())


def _minute_snapshots(sym: str, minutes, start: date, end: date) -> pl.DataFrame:
    """某标的在指定时刻的整条链，按 (标的, 时刻, 月) 缓存到 scripts/_cache/minute/（见 _snapshot_plan）。
    整月一次 load_cached（日期界写进原始时间列，能下推）、单遍 asof_snapshot_lazy、流式引擎 collect（按行组并行解码）。
    2026-10-15 polars 2.0.0 实测 SPY 2026-04（4 个时刻，24.2 万行快照）：现写法 1.5 s / 峰值 1.7 GB；
    旧写法（每天一个查询、每 5 天并成一次 collect、每个时刻各 group_by 一遍）在 1.44.2 是 4.9 s / 2.6 GB，在 2.0 是 7.5–8.0 s。
    试过不更快的：单遍 + 逐天查询（1.44 内存引擎 2.1 s，2.0 流式 6.1 s：几十个分支的 concat 在流式引擎里不并行）；
    整月 + 内存引擎（7.1 s / 5.7 GB）。"""
    files, todo = _snapshot_plan(sym, minutes, start, end)
    _build_snapshots(todo)
    return _read_snapshots(files, start, end)
