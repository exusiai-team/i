"""多腿期权策略日频回测：成交与盯市全部用真实 EOD 盘口（ThetaData 17:15 ET 收盘 bid/ask）。

成交价：买 = mid + s·半价差，卖 = mid − s·半价差（s=1 为对手价，s=0 为中间价）。
盯市：持仓期间按 mid；平仓日按带滑点的平仓价；持有到期按结算价内在价值（现金结算，无滑点、无佣金）。
某腿某天缺报价：沿用上一个报价（ffill）；开仓当天缺报价则放弃这笔。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import polars as pl

COLS = ["date", "expiration", "right", "strike", "bid", "ask", "mid", "iv", "delta", "F", "T"]
F32 = ["bid", "ask", "mid", "iv", "delta", "F", "T"]


def lean(q: pl.DataFrame) -> pl.DataFrame:
    """回测只需要的列；价格/希腊值用 float32、right 用 Enum，内存约减半。strike 保持 float64（按值精确匹配腿）。"""
    return q.select(COLS).filter(pl.col("ask") > 0).with_columns(
        pl.col(F32).cast(pl.Float32), pl.col("right").cast(pl.Enum(["C", "P"])))


class _Slices:
    """按某列排好序的一张表 + 每个键的 (offset, len)：取子表是零拷贝切片，不像 partition_by 那样整表复制一份。"""

    def __init__(self, q: pl.DataFrame, key: str, order: list[str]):
        self.q = q.sort([key] + order)
        idx = self.q.select(pl.col(key)).with_row_index().group_by(key).agg(pl.col("index").min(), pl.len())
        self.pos = {k: (int(a), int(n)) for k, a, n in idx.iter_rows()}

    def get(self, k, default=None):
        p = self.pos.get(k)
        return default if p is None else self.q.slice(*p)

    def __getitem__(self, k):
        return self.q.slice(*self.pos[k])

    def __contains__(self, k):
        return k in self.pos

    def keys(self):
        return self.pos.keys()


@dataclass
class Leg:
    exp: date
    right: str      # "C" / "P"
    strike: float
    qty: int        # +买 −卖


@dataclass
class Trade:
    t0: date
    legs: list[Leg]
    cost0: float             # 每 1 组开仓现金流（>0 付出，<0 收到），含滑点，不含佣金，单位：美元（×100）
    risk: float              # 每 1 组最大亏损（美元），用于仓位
    dates: list = field(default_factory=list)
    pnl: np.ndarray | None = None     # 每 1 组每日 P&L 增量（美元），与 dates 对齐，含佣金
    exit: str = ""
    info: dict = field(default_factory=dict)

    @property
    def total(self) -> float:
        return float(self.pnl.sum()) if self.pnl is not None else 0.0


class Book:
    """一个标的的全部期权盘口 + 结算价。"""

    def __init__(self, q: pl.DataFrame, settle: dict, fee: float = 0.0, slip: float = 0.5, mult: int = 100):
        q = lean(q)
        self.dates = sorted(q["date"].unique().to_list())
        self.di = {d: i for i, d in enumerate(self.dates)}
        self.by_date = _Slices(q, "date", ["expiration", "right", "strike"])
        self.by_exp = _Slices(q, "expiration", ["right", "strike", "date"])
        self.settle = settle
        self.fee, self.slip, self.mult = fee, slip, mult
        self._memo: dict = {}

    MEMO = 4096      # 选腿 / 逐腿盘口的 memo 上限：panel 一个开仓日的 (H, Δ, 宽度) 组合反复用同一到期、同一短腿

    def _cached(self, key, make):
        """结果只读（DataFrame / 行 dict），满了整个清掉：调用方按开仓日顺序扫，旧日子的不会再用。"""
        v = self._memo.get(key)
        if v is None:
            if len(self._memo) >= self.MEMO:
                self._memo.clear()
            v = self._memo[key] = make()
        return v

    def _side(self, t: date, exp: date, right: str) -> pl.DataFrame | None:
        """t 当天、某到期、某方向的全部行权价（含 bid = 0），按行权价升序。"""
        day = self.by_date.get(t)
        if day is None:
            return None
        return self._cached(("side", t, exp, right), lambda: day.filter(
            (pl.col("expiration") == exp) & (pl.col("right") == right)).sort("strike"))

    # ------------------------------------------------------------ 选腿
    def expiry(self, t: date, dte: int, lo: int | None = None, hi: int | None = None, weekday: int | None = None):
        """t 当天挂牌、日历 DTE 在 [lo, hi] 内且最接近 dte 的到期日。"""
        day = self.by_date.get(t)
        if day is None:
            return None
        exps = day["expiration"].unique().to_list()
        lo = dte if lo is None else lo
        hi = dte if hi is None else hi
        c = [e for e in exps if lo <= (e - t).days <= hi and (weekday is None or e.weekday() == weekday)]
        return min(c, key=lambda e: (abs((e - t).days - dte), e)) if c else None

    def chain(self, t: date, exp: date, right: str) -> pl.DataFrame:
        side = self._side(t, exp, right)
        return side if side is None else self._cached(("chain", t, exp, right), lambda: side.filter(pl.col("bid") > 0))

    def by_delta(self, t, exp, right, target):
        c, d = self._cached(("delta", t, exp, right), lambda: (
            lambda c: (c, c["delta"].to_numpy()))(self.chain(t, exp, right).filter(pl.col("delta").is_not_nan())))
        if c.is_empty():
            return None
        i = int(np.argmin(np.abs(d - target)))
        return c.row(i, named=True)

    def row(self, t: date, exp: date, right: str, strike: float) -> dict | None:
        """t 当天这条腿的盘口行（同 by_date[t] 里按 到期 / 方向 / 行权价 过滤后的第一行），没有挂牌 → None。"""
        side = self._side(t, exp, right)
        if side is None:
            return None
        pos = self._cached(("pos", t, exp, right), lambda: {k: i for i, k in reversed(list(enumerate(side["strike"].to_list())))})
        i = pos.get(strike)
        return None if i is None else side.row(i, named=True)

    def by_strike(self, t, exp, right, k, side="out"):
        """最接近 k 的挂牌行权价；side='out' 时只取更虚值一侧（put 更低、call 更高）或正好等于。bid 可以为 0（远端保护腿）。"""
        c = self._side(t, exp, right)
        if c.is_empty():
            return None
        s = c["strike"].to_numpy()
        if side == "out":
            mask = s <= k + 1e-9 if right == "P" else s >= k - 1e-9
            if not mask.any():
                return None
            idx = np.where(mask)[0]
            i = idx[np.argmin(np.abs(s[idx] - k))]
        else:
            i = int(np.argmin(np.abs(s - k)))
        return c.row(int(i), named=True)

    # ------------------------------------------------------------ 模拟
    def _fill(self, qty, mid, bid, ask, opening=True):
        """开仓现金流（付出为正）或平仓所得（收到为正），每股口径。"""
        hs = (ask - bid) / 2
        return qty * (mid + np.sign(qty) * self.slip * hs) if opening else qty * (mid - np.sign(qty) * self.slip * hs)

    def series(self, lg: Leg) -> dict:
        """该腿全部日期的盘口：date -> row dict（只读，按 (到期, 方向, 行权价) memo）。"""
        def make():
            s = self.by_exp[lg.exp].filter((pl.col("right") == lg.right) & (pl.col("strike") == lg.strike))
            return {r["date"]: r for r in s.iter_rows(named=True)}
        return self._cached(("series", lg.exp, lg.right, lg.strike), make)

    def open(self, t0: date, legs: list[Leg], risk: float | str | None = None) -> Trade | None:
        rows = []
        for lg in legs:
            r = self.by_date[t0].filter((pl.col("expiration") == lg.exp) & (pl.col("right") == lg.right)
                                        & (pl.col("strike") == lg.strike))
            if r.is_empty():
                return None
            rows.append(r.row(0, named=True))
        cost = sum(self._fill(lg.qty, r["mid"], r["bid"], r["ask"]) for lg, r in zip(legs, rows)) * self.mult
        if risk is None:
            risk = self.max_loss(legs, cost)
        elif risk == "debit":          # 日历等跨到期结构：最大亏损近似为付出的借方
            risk = cost
        if not np.isfinite(risk) or risk <= 0:
            return None
        return Trade(t0, legs, cost, risk, info={"legs0": rows})

    def max_loss(self, legs, cost):
        """同一到期日结构：到期损益在各行权价/0/∞ 处的最小值。含多个到期日时返回 nan（调用方自己给 risk）。"""
        if len({lg.exp for lg in legs}) > 1:
            return float("nan")
        ks = sorted({lg.strike for lg in legs})
        pts = [0.0] + ks + [ks[-1] * 10]
        pay = [sum(lg.qty * (max(S - lg.strike, 0) if lg.right == "C" else max(lg.strike - S, 0)) for lg in legs)
               for S in pts]
        # 最右端斜率 > 0 以外（净卖 call）视为无限风险
        slope = sum(lg.qty for lg in legs if lg.right == "C")
        if slope < 0:
            return float("inf")
        return -(min(pay) * self.mult - cost)

    def path(self, tr: Trade) -> dict:
        """从 t0 到最早到期日 E 的逐日盯市（mid）与平仓价（带滑点）；E 当天按结算价给 final（未到期为 None）。"""
        E = min(lg.exp for lg in tr.legs)
        ser = [self.series(lg) for lg in tr.legs]
        last = list(tr.info["legs0"])
        q = np.array([lg.qty for lg in tr.legs], dtype=float)
        dates, mark, close = [], [], []
        for i in range(self.di[tr.t0], len(self.dates)):
            t = self.dates[i]
            if t >= E:
                break
            for j in range(len(tr.legs)):
                r = ser[j].get(t)
                if r is not None:
                    last[j] = r
            mid = np.array([r["mid"] for r in last])
            hs = np.array([(r["ask"] - r["bid"]) / 2 for r in last])
            dates.append(t)
            mark.append(float(q @ mid) * self.mult)
            close.append(float(q @ (mid - np.sign(q) * self.slip * hs)) * self.mult)
        S = self.settle.get(E) if E in self.di or E <= self.dates[-1] else None
        final = None
        if S is not None:
            val = 0.0
            for lg, r, sj in zip(tr.legs, last, ser):
                if lg.exp == E:
                    val += lg.qty * (max(S - lg.strike, 0) if lg.right == "C" else max(lg.strike - S, 0))
                else:   # 更远到期的腿：按 E 当天盘口平掉
                    rr = sj.get(E, r)
                    val += self._fill(lg.qty, rr["mid"], rr["bid"], rr["ask"], opening=False)
                    val -= self.fee * abs(lg.qty) / self.mult
            final = val * self.mult
        return {"E": E, "dates": dates, "mark": np.array(mark), "close": np.array(close), "final": final}

    def realize(self, tr: Trade, P: dict, tp: float | None = None, sl: float | None = None,
                exit_dte: int | None = None, exit_on=None) -> Trade:
        """在路径 P 上套平仓规则，返回带逐日 P&L 的新 Trade。tp/sl 以 |cost0|（权利金或借方成本）为基数。
        exit_on(k, P) -> bool：第 k 个交易日收盘是否因信号平仓。"""
        fee = self.fee * sum(abs(lg.qty) for lg in tr.legs)
        base = abs(tr.cost0)
        mark, close, dates = P["mark"], P["close"], P["dates"]
        pnl = [mark[0] - tr.cost0 - fee]
        kind, n = None, len(dates)
        for k in range(1, n):
            gain = close[k] - tr.cost0
            if tp is not None and gain >= tp * base:
                kind = "tp"
            elif sl is not None and gain <= -sl * base:
                kind = "sl"
            elif exit_dte is not None and (P["E"] - dates[k]).days <= exit_dte:
                kind = "time"
            elif exit_on is not None and exit_on(k, P):
                kind = "signal"
            if kind:
                pnl.append(close[k] - fee - mark[k - 1])
                out_dates = dates[:k + 1]
                break
            pnl.append(mark[k] - mark[k - 1])
        else:
            out_dates = list(dates)
            if P["final"] is not None:
                pnl.append(P["final"] - mark[-1])
                out_dates.append(P["E"])
                kind = "expiry"
            else:
                kind = "open"
        return Trade(tr.t0, tr.legs, tr.cost0, tr.risk, out_dates, np.array(pnl), kind, tr.info)

    def run(self, tr: Trade, **rules) -> Trade:
        return self.realize(tr, self.path(tr), **rules)


# ------------------------------------------------------------------ 组合

def portfolio(trades: list[Trade], cal: list[date], risk_frac: float, max_util: float = 1.0, cash_rate: dict | None = None,
              start_equity: float = 1.0, integer_notional: float | None = None) -> tuple[pl.DataFrame, list]:
    """按日历顺序：每笔开仓时 units = risk_frac × 当前权益 / 每组最大亏损；总占用风险 ≤ max_util × 权益。
    integer_notional：给定起始资金（美元）时按整数张数下单（能否执行的检验）。返回每日权益与实际成交的 (trade, units)。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = start_equity if integer_notional is None else integer_notional
    open_pos = []   # (trade, units, idx)
    rows, done = [], []
    streams = sorted({tr.info.get("stream", "") for tr in trades})
    for t in cal:
        day_pnl = 0.0
        by = dict.fromkeys(streams, 0.0)
        keep = []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:     # 多个 Book 的交易日历可能不同：错过的日子并入当天
                day_pnl += u * tr.pnl[k]
                by[tr.info.get("stream", "")] += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        for tr in by_t0.get(t, []):
            u = risk_frac * tr.info.get("w", 1.0) * eq / tr.risk     # info["w"]：该收益流的风险预算倍数
            if integer_notional is not None:
                u = np.floor(u)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = room / tr.risk if integer_notional is None else np.floor(room / tr.risk)
            if u <= 0:
                continue
            day_pnl += u * tr.pnl[0]
            by[tr.info.get("stream", "")] += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        if cash_rate is not None:
            day_pnl += eq * cash_rate.get(t, 0.0)
        eq_prev = eq
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan, *[by[s] / eq_prev for s in streams]))
    schema = [("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)] + [(f"r_{s}", pl.Float64) for s in streams]
    return pl.DataFrame(rows, orient="row", schema=schema), done


def stats(eq: pl.DataFrame, start: date | None = None, end: date | None = None) -> dict:
    e = eq
    if start:
        e = e.filter(pl.col("date") >= start)
    if end:
        e = e.filter(pl.col("date") <= end)
    v = e["equity"].to_numpy()
    if len(v) < 2:
        return {}
    r = v[1:] / v[:-1] - 1
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    dd = v / np.maximum.accumulate(v) - 1
    m = (e.with_columns(pl.col("date").dt.strftime("%Y-%m").alias("m")).group_by("m", maintain_order=True)
         .agg(pl.col("equity").last()))
    mv = np.concatenate([[v[0]], m["equity"].to_numpy()])
    mr = mv[1:] / mv[:-1] - 1
    cagr = (v[-1] / v[0]) ** (1 / yrs) - 1 if yrs > 0 else np.nan
    return {"cagr": cagr, "vol": r.std() * np.sqrt(252), "sharpe": r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan,
            "maxdd": dd.min(), "calmar": cagr / -dd.min() if dd.min() < 0 else np.inf, "worst_m": mr.min(),
            "pos_m": (mr > 0).mean(), "worst_d": r.min()}
