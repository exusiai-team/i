"""thetadatadx（第三方 Rust 客户端，github.com/userFRM/ThetaDataDx，Apache-2.0）的 ThetaData 联网入口。

thetadl / thetaref 只经这里联网；方法名、参数沿用官方 thetadata SDK。返回什么格式由 Client(official=...) 定：
- official=False（thetadl 默认，2026-11-30 起）：thetadatadx 原生格式原样返回、原样落盘（DOWNLOAD.md 二 A1）。
  研究视图在 thetadl 里按文件分派两种格式，并按下面的规则把原生价格还原成官方值，新旧文件视图逐值相同。
- official=True：经 to_official 转成官方 SDK 原始格式（列 / 类型 / 值逐位相同），用于核对与旧格式比对。
列表端点（到期日、行权价）与参考资料（日历、利率）不落 hive，始终转成官方格式。

两边的差别与还原（2026-11-30 实测，IB2/temp/ib3dl/probe_schema.py；决策见 .agents/notes/ 同日笔记）：
- 时间：thetadatadx 给 date（YYYYMMDD 整数）+ ms_of_day（美东），官方给 Datetime(ms, America/New_York)。按美东墙钟拼回。
- expiration：整数 YYYYMMDD → 'YYYY-MM-DD'；right：'C' / 'P' → 'CALL' / 'PUT'；整数列 Int32 → Int64；列序按官方。
- 价格：官方解码是 整数 × PRICE_TYPE_FACTORS[type]，会留下 58.910000000000004 这样的尾差；thetadatadx 给最近的
  双精度 58.91。按 official_price 还原（千分位，三位以上小数按万分位），EOD / OI / 1 分钟报价 / at-time / trade_quote 的
  价格与行权价逐位相同。
- 无价格：官方把服务端 price.type == 0（"没有价格"）解成 NaN，thetadatadx 解成 0.0，单看它的输出分不清"没有价格"和
  "价格是 0"。按端点用本地官方文件定的规则还原：
  · 报价（1 分钟 / 1 秒 / at-time）与 trade_quote：价格为 0 且同侧 size、exchange、condition 都为 0 → NaN。本地官方
    1 分钟报价 QQQ / SPXW / AAPL / VIX 2020–24 共 61 万个 NaN 全部满足这一条，满足这一条却是真 0 的行一行也没有。
    这种行只出现在当天第一笔有效报价之前。
  · EOD：不还原。本地官方 EOD（AAPL / QQQ / SPXW / IWM，2020 / 23 / 26）没有 NaN，满足上一条的 23 行都是真 0。
  · 行序由服务端定，同一请求两次可能不同（官方 SDK 自己也是），本客户端不改行序。
- Greeks（新数据集，没有旧文件要对齐）：没有 size 列，bid、ask 同为 0 时还原成 NaN（330 / 330）；delta / IV 等
  小数位不固定，约三分之一的值与官方差 1 ULP（相对差 ≤ 2.2e-16），原样保留。
- 列表端点：到期日列表、行权价列表补上官方的 symbol 列；行权价列表官方本身没有尾差，只转 Float64。

thetadatadx 的重试关掉（retry_max_attempts=1），重试与退避统一由 thetadl.Downloader 按 _kind 做。
传输层断线（transport error / connection reset / h2 connection closed）后换新的 thetadatadx 客户端再让 thetadl 重试：
2026-11-30 下载机经代理实测，thetadatadx 自己重连后只剩 1 条 h2 连接（4 个请求挤一条，吞吐约 1/3），或不再建连接卡住；
新客户端从头建连接。多个线程同时断线只换一次（按代次），原异常照抛。
同一账户只能有一个会话：本客户端登录后，任何官方 SDK 会话都会失效（反之亦然）。
"""
from __future__ import annotations

import threading
import time
from datetime import date
from pathlib import Path

import polars as pl

NY = 'America/New_York'
TIER_CODES = {'FREE': 0, 'VALUE': 1, 'STANDARD': 2, 'PRO': 3}

# 官方 SDK 各端点的原始列序与类型（2026-11-30 由官方 SDK 实际返回导出）
_S, _F, _I = pl.String, pl.Float64, pl.Int64
_TS = pl.Datetime('ms', NY)
_CONTRACT = {'symbol': _S, 'expiration': _S, 'strike': _F, 'right': _S}
_NBBO = {'bid_size': _I, 'bid_exchange': _I, 'bid': _F, 'bid_condition': _I,
         'ask_size': _I, 'ask_exchange': _I, 'ask': _F, 'ask_condition': _I}
SCHEMAS = {
    'eod': {**_CONTRACT, 'created': _TS, 'last_trade': _TS, 'open': _F, 'high': _F, 'low': _F, 'close': _F,
            'volume': _I, 'count': _I, **_NBBO},
    'oi': {**_CONTRACT, 'timestamp': _TS, 'open_interest': _I},
    'quote': {**_CONTRACT, 'timestamp': _TS, **_NBBO},
    'trade_quote': {**_CONTRACT, 'trade_timestamp': _TS, 'quote_timestamp': _TS, 'sequence': _I,
                    'ext_condition1': _I, 'ext_condition2': _I, 'ext_condition3': _I, 'ext_condition4': _I,
                    'condition': _I, 'size': _I, 'exchange': _I, 'price': _F, **_NBBO},
    'greeks1': {**_CONTRACT, 'timestamp': _TS, 'bid': _F, 'ask': _F, 'delta': _F, 'theta': _F, 'vega': _F, 'rho': _F,
                'epsilon': _F, 'lambda': _F, 'implied_vol': _F, 'iv_error': _F, 'underlying_timestamp': _TS,
                'underlying_price': _F},
}
# 官方时间列 ← (thetadatadx 日期列, 毫秒列)
_TIMES = {
    'eod': {'created': ('date', 'created_ms_of_day'), 'last_trade': ('date', 'last_trade_ms_of_day')},
    'oi': {'timestamp': ('date', 'ms_of_day')},
    'quote': {'timestamp': ('date', 'ms_of_day')},
    'trade_quote': {'trade_timestamp': ('date', 'ms_of_day'), 'quote_timestamp': ('date', 'quote_ms_of_day')},
    'greeks1': {'timestamp': ('date', 'ms_of_day'), 'underlying_timestamp': ('underlying_date', 'underlying_ms_of_day')},
}
_RENAME = {'implied_volatility': 'implied_vol'}
# 按 整数 × 0.01 还原尾差的列（官方的价格类型都是"分"；Greeks 的 delta 等不在内）
_CENTS = ('strike', 'bid', 'ask', 'price', 'open', 'high', 'low', 'close', 'underlying_price')


def _ymd(d) -> str:
    """thetadatadx 的日期 / 到期日参数：'YYYYMMDD'；'*' 原样。"""
    if d is None or d == '*':
        return d
    if isinstance(d, date):
        return d.strftime('%Y%m%d')
    return str(d).replace('-', '')


def _hms(t) -> str | None:
    return None if t is None else (t.strftime('%H:%M:%S') if hasattr(t, 'strftime') else str(t))


def _ny_time(day: str, ms: str) -> pl.Expr:
    """date（YYYYMMDD 整数）+ 美东毫秒 → Datetime(ms, America/New_York)；日期为 0 / 空时为空。"""
    d = pl.col(day).cast(pl.String).str.to_date('%Y%m%d', strict=False)
    return ((d.cast(pl.Datetime('ms')) + pl.duration(milliseconds=pl.col(ms).cast(pl.Int64)))
            .dt.replace_time_zone(NY, ambiguous='earliest', non_existent='null'))


def _iso_date(c: str) -> pl.Expr:
    """YYYYMMDD 整数或文本 → 'YYYY-MM-DD' 文本；已是 ISO 文本则原样。"""
    s = pl.col(c).cast(pl.String)
    return (pl.when(s.str.contains('-')).then(s)
            .otherwise(s.str.to_date('%Y%m%d', strict=False).dt.strftime('%Y-%m-%d')).alias(c))


def _ms_text(c: str) -> pl.Expr:
    """美东毫秒 → 'HH:MM:SS' 文本；0（全天休市）→ 空，同官方日历。"""
    t = pl.duration(milliseconds=pl.col(c))
    hhmmss = pl.format('{}:{}:{}', *(e.cast(pl.String).str.zfill(2) for e in
                                      (t.dt.total_hours(), t.dt.total_minutes() % 60, t.dt.total_seconds() % 60)))
    return pl.when(pl.col(c) > 0).then(hhmmss).otherwise(None).alias(c)


def official_price(c: str) -> pl.Expr:
    """原生价格 → 官方 SDK 解码的值（整数 × PRICE_TYPE_FACTORS[type]，含浮点尾差）。服务端的价格类型不随数据给出：
    按"千分位"还原（整数 × 0.001），小数超过三位的按"万分位"（× 0.0001）。2026-11-30 查本地官方文件 25 万个不同的
    价格 / 行权价（EOD、OI 全部，1 分钟报价 5 个月），这样还原 250,317 / 250,317 逐位相同；只按"分"还原会错 82 个
    （AAPL 拆股后的 100.625 这类三位小数行权价）。"""
    x = pl.col(c)
    m = (x * 1000).round(0)
    return pl.when((x * 1000 - m).abs() > 1e-6).then((x * 10000).round(0) * 0.0001).otherwise(m * 0.001).alias(c)


_cents = official_price


def to_official(df: pl.DataFrame, kind: str, symbol: str) -> pl.DataFrame:
    """thetadatadx 的 DataFrame → 官方 SDK 同端点的原始 DataFrame（列序、类型、值）。缺列时抛 KeyError 并列出实际列。"""
    try:
        return _to_official(df, kind, symbol)
    except pl.exceptions.ColumnNotFoundError as e:
        raise KeyError(f'thetadatadx {kind} 响应缺列：{e}；实际列 {df.columns}') from e


def _to_official(df: pl.DataFrame, kind: str, symbol: str) -> pl.DataFrame:
    df = df.rename({k: v for k, v in _RENAME.items() if k in df.columns})
    schema = SCHEMAS[kind]
    cols = []
    for name, (day, ms) in _TIMES[kind].items():
        cols.append(_ny_time(day, ms).alias(name))
    if 'expiration' in df.columns:
        cols.append(pl.col('expiration').cast(pl.String).str.to_date('%Y%m%d').dt.strftime('%Y-%m-%d').alias('expiration'))
    if 'right' in df.columns:
        cols.append(pl.col('right').replace_strict({'C': 'CALL', 'P': 'PUT'}, default=pl.col('right')).alias('right'))
    if 'symbol' not in df.columns:
        cols.append(pl.lit(symbol).alias('symbol'))
    df = df.with_columns(cols).with_columns(_cents(c) for c in _CENTS if c in df.columns)
    if kind in ('quote', 'trade_quote'):   # 官方 NaN = 服务端"没有价格"（price.type == 0）；EOD 不还原，见文件头
        df = df.with_columns(
            pl.when((pl.col(s) == 0) & (pl.col(f'{s}_size') == 0) & (pl.col(f'{s}_exchange').fill_null(0) == 0)
                    & (pl.col(f'{s}_condition').fill_null(0) == 0)).then(float('nan')).otherwise(pl.col(s)).alias(s)
            for s in ('bid', 'ask'))
    elif kind == 'greeks1':            # 没有 size 列：两侧同为 0 即"没有价格"（一天 330 / 330 命中、无误判；报价表里不能这样认）
        none = (pl.col('bid') == 0) & (pl.col('ask') == 0)
        df = df.with_columns(pl.when(none).then(float('nan')).otherwise(pl.col(s)).alias(s) for s in ('bid', 'ask'))
    missing = [c for c in schema if c not in df.columns]
    if missing:
        raise KeyError(f'thetadatadx {kind} 响应缺列 {missing}；实际列 {df.columns}')
    return df.select(pl.col(c).cast(t) for c, t in schema.items())


# 传输层断线的特征（thetadatadx 的 NetworkError 文本；旧 gRPC 客户端的断流写法也算）
_BROKEN = ('transport error', 'connection_closed', 'h2 connection', 'connection reset', 'End of TCP stream',
           'Stream removed', 'GoAway')


def broken(e: Exception) -> bool:
    s = f'{type(e).__name__} {e}'
    return any(k in s for k in _BROKEN)


class Meter:
    """SDK 调用的计量（只计数，不改行为），给 thetadl 的「诊断」行判断瓶颈用：
    - calls / fails：返回或抛错的 SDK 调用数；rows：数据端点返回的行数（Client._out 里累加）；
    - load = ∫在途调用数 dt（含在 thetadatadx 内排队等槽的调用）；busy = ∫min(在途, 槽数) dt（占着槽的调用）。
    一段时间 Δt 内：槽占用 = Δbusy ÷ (槽数 × Δt)；每次服务耗时 ≈ Δbusy ÷ Δcalls（排队不算）。
    槽占用接近 100% 而行/秒低 → 服务端出数慢，加执行者没用；槽占用低 → 本地没把槽喂满。"""

    def __init__(self, slots: int | None):
        self.slots = slots or 0             # 0 = 不知道槽数，busy 按 load 记
        self._lock = threading.Lock()
        self._t = time.monotonic()
        self._n = 0
        self.calls = self.fails = self.rows = 0
        self.load = self.busy = 0.0

    def _tick(self) -> float:               # 调用方持锁
        now = time.monotonic()
        dt, self._t = now - self._t, now
        self.load += self._n * dt
        self.busy += (min(self._n, self.slots) if self.slots else self._n) * dt
        return now

    def enter(self):
        with self._lock:
            self._tick()
            self._n += 1

    def leave(self, ok: bool):
        with self._lock:
            self._tick()
            self._n -= 1
            self.calls += 1
            self.fails += not ok

    def add_rows(self, n: int):
        with self._lock:
            self.rows += n

    def snapshot(self) -> dict:
        with self._lock:
            t = self._tick()
            return {'t': t, 'calls': self.calls, 'fails': self.fails, 'rows': self.rows, 'load': self.load,
                    'busy': self.busy, 'slots': self.slots}


def diagnose(a: dict, b: dict) -> str:
    """两次 Meter.snapshot 之间的一行诊断（thetadl 定时打印；cloud.py 按「诊断 」前缀取来放进状态评论）。"""
    dt = max(1e-9, b['t'] - a['t'])
    calls, rows = b['calls'] - a['calls'], b['rows'] - a['rows']
    busy, load = b['busy'] - a['busy'], b['load'] - a['load']
    occ = f"{100 * busy / (b['slots'] * dt):.0f}%" if b['slots'] else '—'
    per = f'{busy / calls:.2f}s' if calls else '—'
    size = f'{rows / calls / 1e3:.1f}千' if calls else '—'
    return (f'诊断 {dt / 60:.0f}m：SDK 调用 {calls} 次（失败 {b["fails"] - a["fails"]}）· 槽占用 {occ}'
            f' · 每次 {per} · 每次 {size}行 · {rows / dt / 1e3:.0f} 千行/s · 在途均值 {load / dt:.1f}')


class _Guarded:
    """market_data 的替身：每次调用记下所用客户端的代次；传输层断线时让 Client 换新客户端，原异常照抛（重试交给 thetadl）。
    顺带给 Client.meter 计数（在途数、调用数、失败数）。"""

    def __init__(self, owner):
        self._owner = owner

    def __getattr__(self, name):
        gen, md = self._owner._snapshot()
        fn = getattr(md, name)
        meter = self._owner.meter

        def call(*a, **kw):
            meter.enter()
            ok = False
            try:
                out = fn(*a, **kw)
                ok = True
                return out
            except Exception as e:
                if broken(e):
                    self._owner._reconnect(gen, e)
                raise
            finally:
                meter.leave(ok)
        return call


class Client:
    """thetadl 用到的 6 个官方 SDK 方法的同名替身（参数沿用官方 SDK 的名字与默认值），外加 trade_quote、Greeks 一阶。"""

    def __init__(self, env: Path, slots: int | None = None, official: bool = False):
        self.official = official
        self._env, self._slots = env, slots
        self._lock = threading.Lock()
        self._gen = self.reconnects = 0
        self.meter = Meter(slots)
        self._client, self._raw_md = self._connect()
        self._md = _Guarded(self)
        tiers = dict(self._client.subscription_info())
        self.options_subscription = TIER_CODES.get(str(tiers.get('options', '')).upper())
        self.stock_subscription = TIER_CODES.get(str(tiers.get('stock', '')).upper())

    def _connect(self):
        import thetadatadx as tdx
        cfg = tdx.Config.production()
        cfg.retry_max_attempts = 1          # 重试交给 thetadl.Downloader
        if self._slots:
            cfg.max_concurrent_requests = self._slots
        client = tdx.Client.from_dotenv(str(self._env), cfg)
        return client, client.market_data

    def _snapshot(self):
        with self._lock:
            return self._gen, self._raw_md

    def _reconnect(self, gen: int, err: Exception):
        """换新客户端；gen 不是当前代次说明别的线程已经换过，不再换。新建失败只告警，原异常由调用方照抛。"""
        with self._lock:
            if gen != self._gen:
                return
            try:
                self._client, self._raw_md = self._connect()
            except Exception as e:
                print(f'WARN tdxclient 换新客户端失败：{str(e)[:160]}', flush=True)
                return
            self._gen += 1
            self.reconnects += 1
            n = self.reconnects
        print(f'tdxclient: 传输层断线，已换新客户端（第 {n} 次）：{str(err)[:120]}', flush=True)

    @staticmethod
    def _df(result) -> pl.DataFrame:
        return result.to_polars() if hasattr(result, 'to_polars') else pl.DataFrame(result)

    def _out(self, result, kind: str, symbol: str) -> pl.DataFrame:
        df = self._df(result)
        self.meter.add_rows(df.height)
        return to_official(df, kind, symbol) if self.official else df

    def _narrow(self, strike, right, max_dte, strike_range) -> dict:
        kw = dict(strike=None if strike in (None, '*') else str(strike), right=right, max_dte=max_dte,
                  strike_range=strike_range)
        return {k: v for k, v in kw.items() if v is not None}

    def option_history_eod(self, symbol, expiration, start_date, end_date, strike='*', right='both',
                           max_dte=None, strike_range=None):
        r = self._md.option_history_eod(symbol, _ymd(expiration), _ymd(start_date), _ymd(end_date),
                                        **self._narrow(strike, right, max_dte, strike_range))
        return self._out(r, 'eod', symbol)

    def option_history_open_interest(self, symbol, expiration, date=None, strike='*', right='both', max_dte=None,
                                     strike_range=None, start_date=None, end_date=None):
        kw = {k: _ymd(v) for k, v in dict(date=date, start_date=start_date, end_date=end_date).items() if v}
        r = self._md.option_history_open_interest(symbol, _ymd(expiration), **kw,
                                                  **self._narrow(strike, right, max_dte, strike_range))
        return self._out(r, 'oi', symbol)

    def option_history_quote(self, symbol, expiration, interval='1s', date=None, strike='*', right='both',
                             start_time='09:30:00', end_time='16:00:00', max_dte=None, strike_range=None,
                             start_date=None, end_date=None):
        kw = {k: _ymd(v) for k, v in dict(date=date, start_date=start_date, end_date=end_date).items() if v}
        r = self._md.option_history_quote(symbol, _ymd(expiration), interval=interval, start_time=_hms(start_time),
                                          end_time=_hms(end_time), **kw,
                                          **self._narrow(strike, right, max_dte, strike_range))
        return self._out(r, 'quote', symbol)

    def option_at_time_quote(self, symbol, expiration, start_date, end_date, time_of_day, strike='*', right='both',
                             max_dte=None, strike_range=None):
        r = self._md.option_at_time_quote(symbol, _ymd(expiration), _ymd(start_date), _ymd(end_date), _hms(time_of_day),
                                          **self._narrow(strike, right, max_dte, strike_range))
        return self._out(r, 'quote', symbol)

    def option_history_trade_quote(self, symbol, expiration, date=None, strike='*', right='both',
                                   start_time='09:30:00', end_time='16:00:00', exclusive=True, max_dte=None,
                                   strike_range=None, start_date=None, end_date=None):
        kw = {k: _ymd(v) for k, v in dict(date=date, start_date=start_date, end_date=end_date).items() if v}
        # 官方 SDK 默认 use_time_based_trade_quote=False；thetadatadx 默认 True，会返回另一种配对
        r = self._md.option_history_trade_quote(symbol, _ymd(expiration), start_time=_hms(start_time),
                                                end_time=_hms(end_time), exclusive=exclusive,
                                                use_time_based_trade_quote=False, **kw,
                                                **self._narrow(strike, right, max_dte, strike_range))
        return self._out(r, 'trade_quote', symbol)

    def option_history_greeks_first_order(self, symbol, expiration, date=None, interval='1s', strike='*',
                                          right='both', start_time='09:30:00', end_time='16:00:00',
                                          strike_range=None, start_date=None, end_date=None):
        kw = {k: _ymd(v) for k, v in dict(date=date, start_date=start_date, end_date=end_date).items() if v}
        r = self._md.option_history_greeks_first_order(symbol, _ymd(expiration), interval=interval,
                                                       start_time=_hms(start_time), end_time=_hms(end_time), **kw,
                                                       **self._narrow(strike, right, None, strike_range))
        return self._out(r, 'greeks1', symbol)

    def option_list_expirations(self, symbol):
        df = self._df(self._md.option_list_expirations(symbol))
        return df.select(pl.lit(symbol).alias('symbol'), pl.col(df.columns[0]).cast(pl.String).alias('expiration'))

    # ---- 参考资料（thetaref）：官方 SDK 的列都是文本 / 浮点，见 data/extra/ref/ 现有文件
    def calendar_year(self, year):
        """官方列：date / type / open / close，全是文本（'HH:MM:SS'，休市日 open、close 为空）。
        thetadatadx 给 CalendarDay 对象列表（date 整数、open_time / close_time 美东毫秒、status）。"""
        days = list(self._md.calendar_year(str(year)))
        df = pl.DataFrame({'date': [d.date for d in days], 'type': [d.status for d in days],
                           'open': [d.open_time for d in days], 'close': [d.close_time for d in days]},
                          schema={'date': pl.Int64, 'type': pl.String, 'open': pl.Int64, 'close': pl.Int64})
        return df.select(_iso_date('date'), 'type', *(_ms_text(c) for c in ('open', 'close')))

    def interest_rate_history_eod(self, symbol, start_date, end_date):
        """官方列：created（'YYYY-MM-DD' 文本）/ rate。利率的价格类型是 整数 × 0.0001，按它还原尾差（同 _cents）。"""
        df = self._df(self._md.interest_rate_history_eod(symbol, _ymd(start_date), _ymd(end_date)))
        return df.select(_iso_date('date').alias('created'),
                         ((pl.col('rate').cast(pl.Float64) / 0.0001).round(0) * 0.0001).alias('rate'))

    def option_list_strikes(self, symbol, expiration):
        df = self._df(self._md.option_list_strikes(symbol, _ymd(expiration)))
        return df.select(pl.lit(symbol).alias('symbol'), pl.col(df.columns[0]).cast(pl.Float64).alias('strike'))
