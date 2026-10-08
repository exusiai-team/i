"""u2_i3 引擎：在唯一口径 U 的期权账户上叠加 ETF 模块 / 分时仓 / 期货对冲 / 附加流 / 附带保护腿 / 预留比例 alpha。

为什么单写一个引擎：multi_engine_research/ledger.py 的联合账户建在旧的 831 日历和 B4/B4X 交易缓存上，不认 U 的 RUTW 补位（0.1 张取整）、
IBKR 到期成本和 689 日 U 日历；而 U 的 r3_gapaware.portfolio 只有期权。这里把两者合成：

  * 期权部分与 R3.portfolio 逐位同序（上一日权益定仓、在场最大亏损 <= 权益、尾部情景上限、RUTW 取整 0.1 张）；alpha = 0 且无叠加时
    权益曲线与 unified.run 在 U 日历上逐位相等（self_check 断言）。
  * 日历取 SPY 全部交易日（U 日历起止之间），所以 U 日历之外的 143 个缺期权数据的日子里 ETF 照常盯市；期权在那些日子不开新仓、
    也没有损益（与 U 一致）。无叠加时这些日子权益持平，不影响年化 / 回撤。
  * ETF 模块的顺序、成本、整单拒绝、除息入账与 multi_engine_research/ledger.py 相同：
      1 除息；2 开盘按上一收盘订单成交（先卖后买，买须能用空闲现金付清）；3 期权旧仓损益；4 期权新单（额度 min(权益_B − 占用,
      权益 − ETF 开盘市值 − 占用)，尾部上限按权益_B）；5 收盘盯市；6 收盘定下一开盘订单。权益_B = (1 − alpha) × 上一收盘权益。
  * 期货对冲（X2）按收盘账本 delta 做空 h × 微型股指期货，ETF 复权收盘变化代理；RUTW 补位仓按 delta × 100 × RUT / IWM 折 IWM 股数。
  * 附带保护腿（attach）：保护腿的最大亏损（权利金 + 佣金）与卖方共用同一份额度，保护腿的赔付不进尾部上限（N6 的做法）。
ETF 日线只读 data/yf（不下载）；分红由 adj/close 反推（同 multi_engine_research/common.dividends，噪声阈值 2e-5）。
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field, replace
from datetime import date
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import r3_gapaware as R3
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))
import tail as TL  # noqa: E402

FEE = 0.65
CONDS = U.CONDS
TICKERS = ("SPY", "QQQ", "TLT", "GLD", "XLE", "IWM")
M1_UNIVERSE = ("SPY", "QQQ", "TLT", "GLD", "XLE")
M1_CAPS = (({"SPY", "QQQ"}, 0.40), ({"TLT"}, 0.40), ({"GLD"}, 0.40), ({"XLE"}, 0.20))
M3_UNIVERSE = ("SPY", "QQQ", "IWM")


# ------------------------------------------------------------------ ETF 数据
@lru_cache(maxsize=None)
def daily(tk: str) -> pl.DataFrame:
    p = C.data.YF / f"{tk.replace('^', '_')}.parquet"
    if not p.exists():
        raise FileNotFoundError(f"缺本地日线 {p}：离线研究不下载")
    return pl.read_parquet(p).sort("date")


def dividends(tk: str, tol: float = 2e-5) -> dict:
    d = daily(tk)
    r = (d["adj"] / d["close"]).to_numpy()
    c = d["close"].to_numpy()
    dates = d["date"].to_list()
    m = r[:-1] / r[1:]
    return {dates[i + 1]: float(c[i] * (1 - m[i])) for i in np.where(1 - m > tol)[0]}


class Panel:
    def __init__(self, tickers, start: date, end: date):
        self.tickers = tuple(tickers)
        self.dates = [d for d in daily("SPY")["date"].to_list() if start <= d <= end]
        self.ix = {d: i for i, d in enumerate(self.dates)}
        n = len(self.dates)
        self.adj, self.open, self.close = (np.full((n, len(self.tickers)), np.nan) for _ in range(3))
        self.div = []
        for j, tk in enumerate(self.tickers):
            d = daily(tk)
            for dt, o, c, a in zip(d["date"].to_list(), d["open"].to_numpy(), d["close"].to_numpy(), d["adj"].to_numpy()):
                i = self.ix.get(dt)
                if i is not None:
                    self.adj[i, j], self.open[i, j], self.close[i, j] = a, o, c
            self.div.append({k: v for k, v in dividends(tk).items() if k in self.ix})

    def week_last(self) -> set:
        return {a for a, b in zip(self.dates, self.dates[1:]) if a.isocalendar()[:2] != b.isocalendar()[:2]}


class _View:
    def __init__(self, P, tickers):
        self.tickers = tuple(tickers)
        self.adj = P.adj[:, [P.tickers.index(t) for t in tickers]]


def m1_weights(P, i: int, lookback: int, force_on: bool = False):
    need = max(lookback, 60)
    if i < need:
        return None
    a = P.adj[i - need:i + 1]
    if np.isnan(a).any():
        return None
    mom = a[-1] / a[-1 - lookback] - 1
    r = a[-60:] / a[-61:-1] - 1
    vol = np.maximum(r.std(axis=0, ddof=1) * np.sqrt(252), 0.05)
    w = (1 / vol) / (1 / vol).sum()
    if not force_on:
        w = w * (mom > 0)
    for group, cap in M1_CAPS:
        idx = [P.tickers.index(t) for t in group]
        s = w[idx].sum()
        if s > cap:
            w[idx] *= cap / s
    cov = np.cov(r, rowvar=False, ddof=1) * 252
    sp = float(np.sqrt(max(w @ cov @ w, 0.0)))
    if sp > 0.08:
        w = w * (0.08 / sp)
    return w


def m3_signal(P, i: int, th: float):
    if i < 201:
        return None
    best, score = None, 0.0
    for j in range(len(P.tickers)):
        a = P.adj[i - 200:i + 1, j]
        if np.isnan(a).any() or not a[-1] > a[-200:].mean():
            continue
        r = a[1:] / a[:-1] - 1
        sig = r[-21:-1].std(ddof=1)
        if not sig > 0:
            continue
        z = r[-1] / sig
        if r[-1] < -th * sig and (best is None or z < score):
            best, score = j, z
    return best


def m3_exit(P, i: int, j: int) -> bool:
    a = P.adj[i - 4:i + 1, j]
    return bool(a[-1] > a.mean())


@dataclass(frozen=True)
class Costs:
    bps: float = 2.0
    cmult: float = 1.0

    def fill(self, px, n):
        return px * (1 + self.bps / 1e4) if n > 0 else px * (1 - self.bps / 1e4)

    def commission(self, n):
        return self.cmult * max(1.0, 0.005 * abs(n))


BASE, STRESS = Costs(2.0, 1.0), Costs(10.0, 2.0)
COSTS_FOR_SLIP = {0.5: BASE, 1.0: STRESS}


class M1:
    def __init__(self, P, lookback, force_on=False, name=None):
        self.P, self.L, self.force_on = P, lookback, force_on
        self.cols = [P.tickers.index(t) for t in M1_UNIVERSE]
        self.wk = P.week_last()
        self.name = name or f"M1_{lookback}"
        self.sub = _View(P, M1_UNIVERSE)

    def orders(self, i, budget, shares):
        t = self.P.dates[i]
        if t not in self.wk:
            return {}
        w = m1_weights(self.sub, i, self.L, self.force_on)
        if w is None:
            return {}
        out = {}
        for wj, j in zip(w, self.cols):
            px = self.P.close[i, j]
            tgt = int(math.floor(wj * max(budget, 0.0) * 0.95 / px)) if px > 0 else 0
            d = tgt - shares.get(j, 0)
            if d:
                out[j] = d
        return out

    def filled(self, j, n, i):
        pass

    def rejected(self, j, n, i):
        pass


class M3:
    def __init__(self, P, th, name=None):
        self.P, self.th = P, th
        self.cols = [P.tickers.index(t) for t in M3_UNIVERSE]
        self.name = name or f"M3_{int(round(th * 10))}"
        self.sub = _View(P, M3_UNIVERSE)
        self.days = 0

    def orders(self, i, budget, shares):
        held = [j for j, n in shares.items() if n]
        if held:
            j = held[0]
            self.days += 1
            if self.days >= 3 or m3_exit(self.sub, i, self.cols.index(j)):
                return {j: -shares[j]}
            return {}
        k = m3_signal(self.sub, i, self.th)
        if k is None:
            return {}
        j = self.cols[k]
        n = int(math.floor(max(budget, 0.0) * 0.95 / self.P.close[i, j]))
        return {j: n} if n > 0 else {}

    def filled(self, j, n, i):
        if n > 0:
            self.days = 0

    def rejected(self, j, n, i):
        pass


class TuWe:
    """X3：下一交易日是周二时在本收盘用空闲现金下单（周二开盘买），下一交易日不是周二 / 周三时卖（周四开盘前清仓）。"""
    free_cash = True

    def __init__(self, P, basket, name=None):
        self.P, self.basket = P, basket
        self.cols = [P.tickers.index(t) for t in M1_UNIVERSE]
        self.sub = _View(P, M1_UNIVERSE)
        self.name = name or ("X3_basket" if basket else "X3_spy")

    def orders(self, i, budget, shares):
        if i + 1 >= len(self.P.dates):
            return {}
        nxt = self.P.dates[i + 1].weekday()
        if any(shares.values()):
            return {j: -n for j, n in shares.items() if n} if nxt not in (1, 2) else {}
        if nxt != 1:
            return {}
        if self.basket:
            w = m1_weights(self.sub, i, 126, force_on=True)
            if w is None:
                return {}
            pairs = zip(w, self.cols)
        else:
            pairs = [(1.0, self.P.tickers.index("SPY"))]
        out = {}
        for wj, j in pairs:
            n = int(math.floor(wj * max(budget, 0.0) * 0.95 / self.P.close[i, j]))
            if n > 0:
                out[j] = n
        return out

    def filled(self, j, n, i):
        pass

    def rejected(self, j, n, i):
        pass


# ------------------------------------------------------------------ 期货对冲（X2）
@dataclass
class Fut:
    h: float
    dtab: dict
    comm: float
    ticks: float
    mult: dict = field(default_factory=lambda: {"IWM": 50, "SPY": 50})
    tick: dict = field(default_factory=lambda: {"IWM": 0.50, "SPY": 1.25})
    margin: dict = field(default_factory=lambda: {"IWM": 1000.0, "SPY": 2500.0})


FUT_COST = {0.5: (0.85, 1.0), 1.0: (1.70, 2.0)}


def delta_table(trades, sym) -> dict:
    """{(标的, 日期, 到期, 行权价): put delta}，只取交易用到的腿。RUTW 补位仓取 enriched_RUTW 的 delta。"""
    need = {}
    for tr in trades:
        s = sym[tr.info["stream"]]
        for l in tr.legs:
            need.setdefault(s, set()).add((l.exp, l.strike))
    out = {}
    paths = {"IWM": C.OPT / "_enriched" / "IWM_dte50.parquet", "SPY": C.OPT / "_enriched" / "SPY_dte50.parquet",
             "RUTW": C.OPT.parent / "multi_engine_research" / "out" / "enriched_RUTW.parquet"}
    for s, pairs in need.items():
        if s not in paths:
            continue
        keys = pl.DataFrame({"expiration": [p[0] for p in pairs], "strike": [p[1] for p in pairs]})
        d = (pl.scan_parquet(paths[s]).filter(pl.col("right") == "P").select("date", "expiration", "strike", "delta")
             .join(keys.lazy(), on=["expiration", "strike"]).collect())
        for dt, e, k, dl in d.iter_rows():
            if dl is not None and np.isfinite(dl):
                out[(s, dt, e, k)] = dl
    return out


def book_delta(open_pos, t, dtab, last, sym, P, spot):
    """收盘 t 在场账本的 delta 股数（折成 IWM / SPY 股数）。缺当日 delta 用该腿最近一次已知值。"""
    out = {"IWM": 0.0, "SPY": 0.0}
    for tr, u in open_pos:
        s = sym[tr.info["stream"]]
        tgt = "SPY" if s == "SPY" else "IWM"
        scale = 1.0
        if s == "RUTW":
            scale = spot["RUTW"][t] / spot["IWM"][t]
        for l in tr.legs:
            k = (s, t, l.exp, l.strike)
            dl = dtab.get(k)
            if dl is None:
                dl = last.get((s, l.exp, l.strike), 0.0)
            else:
                last[(s, l.exp, l.strike)] = dl
            out[tgt] += u * l.qty * dl * 100 * scale
    return out


# ------------------------------------------------------------------ 账户
def shocks_for(spot, t, scen):
    out = []
    for di, ds in scen:
        x = {"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds)}
        if "RUTW" in spot:
            x["RUTW"] = spot["RUTW"][t] * (1 - di)
        if "QQQ" in spot:
            x["QQQ"] = spot["QQQ"][t] * (1 - 1.2 * ds)
        out.append(x)
    return out


def put_pay(tr, price):
    return TL.unit_payoff([(l.strike, l.qty) for l in tr.legs if l.right == "P"], price)


def account(trades, sym, scen, caps, capital, P, days, calset, spot, *, alpha=0.0, lot=None, extra_caps=None, modules=(),
            costs=BASE, fut: Fut | None = None, attach=None, fixed_units=None, stress=None):
    """modules: [(模块, 占总权益份额)]；attach(tr) -> (保护腿 Trade, 每组卖方配几张) 或 None；
    fixed_units: {id(tr): 张数} 把期权张数冻结（归因诊断，不可交易）。
    返回 dict(eq=DataFrame[date, equity/capital], rows, done, hedge_done)。"""
    lot = lot if lot is not None else {"RUTW": 0.1}
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    shares = [dict() for _ in modules]
    pending = [dict() for _ in modules]
    open_pos = []                     # [tr, u, k]
    hopen = []
    used = 0.0
    etf_mv_prev = 0.0
    rows, done, hdone = [], [], []
    hn = {"IWM": 0, "SPY": 0}
    hlast = {}
    scen_min = np.zeros(len(stress)) if stress is not None else None
    hcol = {s: P.tickers.index(s) for s in hn} if fut is not None else {}
    for t in days:
        i = P.ix[t]
        o, c = P.open[i], P.close[i]
        cprev = P.close[i - 1] if i > 0 else c
        etf_flow = comm = 0.0
        for sh in shares:
            for j, n in sh.items():
                d = P.div[j].get(t)
                if d and n:
                    etf_flow += n * d
        mv_before = sum(n * cprev[j] for sh in shares for j, n in sh.items())
        free_cash = eq - etf_mv_prev + etf_flow - used           # 现金 + 期权市值 − 占用
        orders = [(m, j, n) for m, pd in enumerate(pending) for j, n in pd.items() if n < 0] + \
                 [(m, j, n) for m, pd in enumerate(pending) for j, n in pd.items() if n > 0]
        for m, j, n in orders:
            if not np.isfinite(o[j]) or o[j] <= 0:
                modules[m][0].rejected(j, n, i)
                continue
            px = costs.fill(o[j], n)
            cm = costs.commission(n)
            cost = n * px + cm
            if n > 0 and cost > free_cash + 1e-9:
                modules[m][0].rejected(j, n, i)
                continue
            free_cash -= cost
            etf_flow -= cost
            comm += cm
            shares[m][j] = shares[m].get(j, 0) + n
            if shares[m][j] == 0:
                del shares[m][j]
            modules[m][0].filled(j, n, i)
        pending = [dict() for _ in modules]
        etf_mv_open = sum(n * o[j] for sh in shares for j, n in sh.items())
        # 期权旧仓
        # U 日历之外的日子（缺期权数据）不处理期权：旧仓损益留到下一个 U 日历日再入账，与 R3.portfolio 同序
        incal = t in calset
        day_pnl = 0.0
        if incal:
            keep = []
            for tr, u, k in open_pos:
                while k < len(tr.dates) and tr.dates[k] <= t:
                    day_pnl += u * tr.pnl[k]
                    k += 1
                if k < len(tr.dates):
                    keep.append((tr, u, k))
            open_pos = keep
            keep = []
            for tr, u, k in hopen:
                while k < len(tr.dates) and tr.dates[k] <= t:
                    day_pnl += u * tr.pnl[k]
                    k += 1
                if k < len(tr.dates):
                    keep.append((tr, u, k))
            hopen = keep
            used = sum(u * tr.risk for tr, u, _ in open_pos) + sum(u * tr.risk for tr, u, _ in hopen)
        todays = by_t0.get(t, []) if incal else []
        eqB = (1.0 - alpha) * eq
        wd = t.weekday()
        day_caps = caps.get(wd) if isinstance(caps, dict) else caps
        x_caps = extra_caps.get(wd) if (extra_caps and day_caps is None and any(x.info.get("extra") for x in todays)) else None
        sh = book = None
        if (day_caps is not None or x_caps is not None) and todays:
            sh = shocks_for(spot, t, scen)
            book = [sum(u * put_pay(tr, x[sym[tr.info["stream"]]]) for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            s = sym[tr.info["stream"]]
            q = lot.get(s, 1.0)
            tcaps = day_caps if day_caps is not None else (x_caps if tr.info.get("extra") else None)
            if fixed_units is not None and not tr.info.get("extra"):
                u = fixed_units.get(id(tr), 0.0)
                if u <= 0:
                    continue
            else:
                u = math.floor(0.1 * tr.info.get("w", 1.0) * eqB / tr.risk / q + 1e-9) * q
                room = eqB - used
                free = eq - etf_mv_open - used
                if free < room:
                    room = free
                if u * tr.risk > room:
                    u = math.floor(room / tr.risk / q + 1e-9) * q
                if sh is not None and tcaps is not None:
                    pay = [put_pay(tr, x[s]) for x in sh]
                    for p, b, cc in zip(pay, book, tcaps):
                        if p < 0:
                            u = min(u, math.floor((cc * eqB + b) / -p / q + 1e-9) * q)
                u = max(u, 0.0)
            nh, htr = 0, None
            if attach is not None and u > 0:
                a = attach(tr)
                if a is not None:
                    htr, ratio = a
                    while u > 0:
                        nh = int(math.floor(ratio * u + 0.5))
                        if u * tr.risk + nh * htr.risk <= min(eqB - used, eq - etf_mv_open - used) + 1e-8 or fixed_units is not None:
                            break
                        u -= q
                    if u <= 0:
                        nh = 0
            if u <= 0:
                continue
            if sh is not None and tcaps is not None:
                pay = [put_pay(tr, x[s]) for x in sh]
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
            if nh > 0:
                day_pnl += nh * htr.pnl[0]
                used += nh * htr.risk
                hdone.append((htr, nh))
                if len(htr.dates) > 1:
                    hopen.append((htr, nh, 1))
        if stress is not None and incal:
            # 账户级情景：期权到期内在价值 + ETF 持仓按同跌幅（SPY / QQQ（1.2×）/ IWM；债、金、能源不冲击）的市值损失，除以定仓用权益
            sh2 = shocks_for(spot, t, stress)
            etf_ts = [(P.tickers[j], n * c[j]) for sh_ in shares for j, n in sh_.items()]
            vals = []
            for x, (di, ds) in zip(sh2, stress):
                v = sum(u * put_pay(tr, x[sym[tr.info["stream"]]]) for tr, u, _ in open_pos)
                for tk, mv in etf_ts:
                    v -= mv * {"IWM": di, "SPY": ds, "QQQ": 1.2 * ds}.get(tk, 0.0)
                vals.append(v / eq)
            scen_min = np.minimum(scen_min, vals)
        # 期货对冲
        hpnl = 0.0
        if fut is not None:
            for s_, j in hcol.items():
                if hn[s_]:
                    hpnl += hn[s_] * fut.mult[s_] * P.close[i - 1, j] * (P.adj[i, j] / P.adj[i - 1, j] - 1)
            D = book_delta([(tr, u) for tr, u, _ in open_pos], t, fut.dtab, hlast, sym, P, spot)
            tgt = {s_: -int(round(fut.h * D[s_] / fut.mult[s_])) for s_ in hn}
            need = sum(abs(v) * fut.margin[s_] for s_, v in tgt.items())
            free_h = eq - etf_mv_open - used
            if need > max(free_h, 0.0) and need > 0:
                f = max(free_h, 0.0) / need
                tgt = {s_: -int(math.floor(abs(v) * f)) for s_, v in tgt.items()}
            cost = sum(abs(tgt[s_] - hn[s_]) * (fut.comm + fut.ticks * fut.tick[s_]) for s_ in hn)
            hn = tgt
            hpnl -= cost
        etf_mv = sum(n * c[j] for sh_ in shares for j, n in sh_.items())
        etf_pnl = etf_flow + etf_mv - mv_before
        eq += day_pnl + etf_pnl + hpnl
        rows.append((t, eq, day_pnl, etf_pnl, hpnl, etf_mv, used))
        for m, (mod, frac) in enumerate(modules):
            if t != days[-1]:
                budget = frac * (max(eq - etf_mv - used, 0.0) if getattr(mod, "free_cash", False) else eq)
                pending[m] = mod.orders(i, budget, shares[m])
        etf_mv_prev = etf_mv
    df = pl.DataFrame([(r[0], r[1]) for r in rows], orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)])
    df = df.with_columns(pl.col("equity") / capital)
    aux = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("eq", pl.Float64), ("opt_pnl", pl.Float64),
                                                   ("etf_pnl", pl.Float64), ("hedge_pnl", pl.Float64), ("etf_mv", pl.Float64),
                                                   ("used", pl.Float64)])
    return dict(eq=df, aux=aux, done=done, hdone=hdone, scen_min=scen_min)


# ------------------------------------------------------------------ U 交易 / 档位
def _g(w):
    return {n: v * (0.25 if n in R3.MON_TUE else 1.0) for n, v in w.items()}


@lru_cache(maxsize=None)
def u_trades(tier: str, slip: float, model: str = "min_0.0025"):
    """(交易, sym, 情景, 上限)：与 unified.run_tier 同一条构造链；model 可换到期模型（hold / rule / min_b / deliver …）。"""
    lib = TR._lib()
    S = lib.S
    w = dict(S.TIERS[tier])
    tr, sym = R3.build(w, slip, lib.Gates(basis="patched"), True)
    if model != "hold":
        tr = ER.adjust(tr, sym, slip, model)
    return tr, sym, S.tail_scen(tier), S.TAIL_CAP.get(tier)


@lru_cache(maxsize=None)
def ctx():
    lib = TR._lib()
    cal = list(lib.CAL)
    start, end = cal[0], cal[-1]
    P = Panel(TICKERS, date(2020, 1, 1), end)
    days = [d for d in P.dates if start <= d <= end]
    spot = dict(U.spot())
    q = daily("QQQ")
    spot["QQQ"] = dict(zip(q["date"].to_list(), q["close"].to_list()))
    return dict(lib=lib, P=P, days=days, calset=set(cal), spot=spot)


def run_tier(tier, slip, cap, *, model="min_0.0025", extra=(), extra_sym=None, extra_caps=None, trade_map=None, **kw):
    """U 档位 + 叠加。extra: 附加交易（info 里须有 stream / w / extra）；extra_sym: {stream: 标的}；trade_map: 可换掉基础交易。"""
    X = ctx()
    tr, sym, scen, caps = u_trades(tier, slip, model)
    if trade_map is not None:
        tr = trade_map(tr, sym)
    tr = list(tr) + list(extra)
    sym = {**sym, **(extra_sym or {})}
    kw.setdefault("costs", COSTS_FOR_SLIP[slip])
    kw.setdefault("stress", stress_set())
    return account(tr, sym, scen, caps, cap, X["P"], X["days"], X["calset"], X["spot"], extra_caps=extra_caps, **kw)


def stress_set():
    return TR._lib().S.tail_scen("B4X")                 # 16 个情景：7 个同跌 + 4 个浅跌 / 错位 + 5 个历史拟合


SHALLOW = (7, 8, 9, 10)


def scen_cols(res):
    v = res["scen_min"]
    if v is None:
        return {}
    deep = [x for i, x in enumerate(v) if i not in SHALLOW]
    return dict(scen_worst=float(min(v)), scen_worst_deep=float(min(deep)), scen_worst_shallow=float(min(v[list(SHALLOW)])))


def mt(eq):
    return TR._lib().metrics(eq)


def self_check(tiers=("B4G", "B4XG", "B4", "B4X", "C80G")):
    """alpha = 0 且无叠加时，权益曲线在 U 日历上与 unified.run_tier 逐位相等。"""
    X = ctx()
    worst = 0.0
    for t in tiers:
        for slip, cap in CONDS:
            a = run_tier(t, slip, cap)["eq"]
            b, _, _ = U.run_tier(t, slip, cap)
            aa = a.filter(pl.col("date").is_in(list(X["calset"]))).sort("date")
            bb = b.sort("date")
            assert aa["date"].to_list() == bb["date"].to_list(), (t, slip, cap)
            worst = max(worst, float(np.abs(aa["equity"].to_numpy() - bb["equity"].to_numpy()).max()))
    return worst


def etf_stats(res):
    """ETF / 对冲 / 期权的逐日收益占权益之和（%），平均 ETF 敞口。"""
    a = res["aux"]
    prev = np.concatenate([[a["eq"][0] - a["opt_pnl"][0] - a["etf_pnl"][0] - a["hedge_pnl"][0]], a["eq"].to_numpy()[:-1]])
    return dict(etf_ret_sum=float((a["etf_pnl"].to_numpy() / prev).sum() * 100), hedge_ret_sum=float((a["hedge_pnl"].to_numpy() / prev).sum() * 100),
                opt_ret_sum=float((a["opt_pnl"].to_numpy() / prev).sum() * 100),
                avg_etf_share=float((a["etf_mv"] / a["eq"]).mean()))


def pair_rows(rows_c, rows_b):
    """候选 vs 基线（同一档位、同 6 个条件，按 (slip, capital) 配对）：双优个数、Calmar 提升个数、年化 / 回撤 / Calmar 差中位。"""
    dual = cal_up = 0
    dg, dd, dc = [], [], []
    for r in rows_c:
        b = next(x for x in rows_b if x["slip"] == r["slip"] and x["capital"] == r["capital"])
        dual += (r["cagr"] >= b["cagr"]) and (r["dd"] >= b["dd"])
        cal_up += r["calmar"] > b["calmar"]
        dg.append((r["cagr"] - b["cagr"]) * 100)
        dd.append((r["dd"] - b["dd"]) * 100)
        dc.append(r["calmar"] / b["calmar"] - 1 if b["calmar"] > 0 else np.nan)
    return dict(dual=int(dual), calmar_up=int(cal_up), n=len(rows_c), dcagr_med=float(np.median(dg)), dcagr_min=float(min(dg)),
                ddd_med=float(np.median(dd)), ddd_min=float(min(dd)), dcalmar_med=float(np.nanmedian(dc)))


def main_pt(rows):
    r = next(x for x in rows if x["slip"] == 0.5 and x["capital"] == 25_000)
    return r
