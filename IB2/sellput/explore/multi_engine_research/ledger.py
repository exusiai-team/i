"""统一账户台账：整数股 ETF 模块（M1/M3）+ 冻结的 B4/B4X 期权流（b7_research/accounting.simulate 的 exec 口径）。

每个交易日 t 的顺序（registry.json "combined"）：
  1. 除息：t 日除息的标的，按 t−1 收盘持股入账现金（空头会付出，本轮无空头）。
  2. 开盘：执行 t−1 收盘产生的 ETF 订单；先卖后买、模块顺序 M1→M3；买单须能用空闲现金付清，否则整单拒绝（记日志）。
     空闲现金 = 现金 + 期权市值 − 在场价差最大亏损之和（期权占用不能再花一次；ETF 不借钱）。
  3. 期权：旧仓按缓存逐日损益入账、到期转现金（与 accounting.simulate 逐位同序）。
  4. 收盘：B4 新单按 E_B = (1−alpha) × 上一收盘总权益定仓；额度 = min(max_util × E_B − 占用, 上一收盘总权益 − ETF 市值 − 占用)；
     尾部上限按 E_B 核 B4 自己的账本。alpha = 0 且无 ETF 时与 accounting.simulate / tail.portfolio_tail 逐位一致。
  5. ETF 按收盘价盯市；可选现金利息（C0 表二）；权益 = 上一权益 + 期权当日损益 + ETF 当日损益 + 利息。
  6. 各模块用本日收盘总权益 × 份额 定下一开盘的订单。
每日台账核对：现金 + ETF 市值 + 期权市值 = 权益。
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field

import numpy as np

import common as C
import me_signals as SG

sys.path[:0] = [str(C.OPT), str(C.OPT / "b7_research"), str(C.OPT / "b2_gate_research")]
from tail import cap_units, shocked, unit_payoff  # noqa: E402

FEE = 0.65


@dataclass(frozen=True)
class Costs:
    bps: float = 2.0
    cmult: float = 1.0

    def fill(self, px: float, n: int) -> float:
        return px * (1 + self.bps / 1e4) if n > 0 else px * (1 - self.bps / 1e4)

    def commission(self, n: int) -> float:
        return self.cmult * max(1.0, 0.005 * abs(n))


BASE = Costs(2.0, 1.0)
STRESS = Costs(10.0, 2.0)
COSTS_FOR_SLIP = {0.5: BASE, 1.0: STRESS}


# ---------------------------------------------------------------- 模块

class _View:
    """模块自己的列视图（构造时复制一次，信号函数只读 tickers/adj）。"""

    def __init__(self, P, tickers):
        self.tickers = tuple(tickers)
        self.adj = P.adj[:, [P.tickers.index(t) for t in tickers]]


class M1:
    kind = "M1"

    def __init__(self, P: SG.Panel, lookback: int, force_on: bool = False, name: str | None = None):
        self.P, self.L, self.force_on = P, lookback, force_on
        self.cols = [P.tickers.index(t) for t in SG.M1_UNIVERSE]
        self.wk = P.week_last()
        self.name = name or f"M1_{lookback}{'_passive' if force_on else ''}"
        self.sub = _View(P, SG.M1_UNIVERSE)

    def orders(self, i: int, budget: float, shares: dict) -> dict:
        t = self.P.dates[i]
        if t not in self.wk:
            return {}
        w = SG.m1_weights(self.sub, i, self.L, self.force_on)
        if w is None:
            return {}
        out = {}
        for wj, j in zip(w, self.cols):
            px = self.P.close[i, j]
            tgt = int(math.floor(wj * max(budget, 0.0) * (1 - 0.05) / px)) if px > 0 else 0
            d = tgt - shares.get(j, 0)
            if d:
                out[j] = d
        return out

    def filled(self, j, n, i):
        pass

    def rejected(self, j, n, i):
        pass


class M3:
    kind = "M3"

    def __init__(self, P: SG.Panel, th: float, name: str | None = None):
        self.P, self.th = P, th
        self.cols = [P.tickers.index(t) for t in SG.M3_UNIVERSE]
        self.name = name or f"M3_{int(round(th * 10))}"
        self.sub = _View(P, SG.M3_UNIVERSE)
        self.days = 0
        self.entries = 0

    def orders(self, i: int, budget: float, shares: dict) -> dict:
        held = [j for j, n in shares.items() if n]
        if held:
            j = held[0]
            self.days += 1
            if self.days >= 3 or SG.m3_exit_signal(self.sub, i, self.cols.index(j)):
                return {j: -shares[j]}
            return {}
        k = SG.m3_signal(self.sub, i, self.th)
        if k is None:
            return {}
        j = self.cols[k]
        n = int(math.floor(max(budget, 0.0) * (1 - 0.05) / self.P.close[i, j]))
        return {j: n} if n > 0 else {}

    def filled(self, j, n, i):
        if n > 0:
            self.days = 0
            self.entries += 1

    def rejected(self, j, n, i):
        pass


class TuWeSleeve:
    """X3 分时仓：下一交易日是周二时，在本收盘用空闲现金定单（周二开盘买），下一交易日不是周二/周三时卖（周四开盘前清仓）。
    B4/B4X 只在周一、周四、周五收盘开仓，所以本仓在每个 B4 开仓收盘都是空的，不挤占 B4 定仓。"""
    free_cash = True

    def __init__(self, P: SG.Panel, basket: bool, name: str | None = None):
        self.P, self.basket = P, basket
        self.cols = [P.tickers.index(t) for t in SG.M1_UNIVERSE]
        self.sub = _View(P, SG.M1_UNIVERSE)
        self.name = name or ("X3_basket" if basket else "X3_spy")

    def orders(self, i: int, budget: float, shares: dict) -> dict:
        if i + 1 >= len(self.P.dates):
            return {}
        nxt = self.P.dates[i + 1].weekday()
        if any(shares.values()):
            return {j: -n for j, n in shares.items() if n} if nxt not in (1, 2) else {}
        if nxt != 1:
            return {}
        if self.basket:
            w = SG.m1_weights(self.sub, i, 126, force_on=True)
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


class RandomM3(M3):
    """随机入场对照（归因诊断，不是候选）：在 M3 宇宙里处于 200 日上行趋势的日子，以概率 p 随机选一个标的入场，出场同 M3。"""

    def __init__(self, P, p: float, rng, name="M3_random"):
        super().__init__(P, 1.5, name)
        self.p, self.rng = p, rng

    def orders(self, i, budget, shares):
        held = [j for j, n in shares.items() if n]
        if held:
            return super().orders(i, budget, shares)
        if i < 201 or self.rng.random() >= self.p:
            return {}
        ok = [j for j in self.cols if not np.isnan(self.P.adj[i - 200:i + 1, j]).any()
              and self.P.adj[i, j] > self.P.adj[i - 199:i + 1, j].mean()]
        if not ok:
            return {}
        j = ok[int(self.rng.integers(len(ok)))]
        n = int(math.floor(max(budget, 0.0) * 0.95 / self.P.close[i, j]))
        return {j: n} if n > 0 else {}


# ---------------------------------------------------------------- B4 期权流（accounting.simulate exec 同序）

class _Pos:
    __slots__ = ("tr", "u", "k", "cum", "fee")

    def __init__(self, tr, u):
        self.tr, self.u, self.k, self.cum = tr, u, 0, 0.0
        self.fee = FEE * sum(abs(l.qty) for l in tr.legs)

    @property
    def value(self):
        return self.u * (self.tr.cost0 + self.fee + self.cum)


@dataclass
class B4Spec:
    trades: list
    scen: tuple
    caps: object
    spot: dict
    sym: dict
    alpha: float = 0.0
    risk_frac: float = 0.1
    max_util: float = 1.0
    extra_caps: dict | None = None      # X4：{星期几: 上限元组}，只作用于 info["extra"] 的新流（B4 自己没有上限的日子）
    frozen: dict | None = None          # 归因诊断：{id(B4 交易): 张数}，B4 张数冻结为基线成交，只给新流定仓（不可交易）


def shocked2(spot: dict, t, scen) -> list[dict]:
    """tail.shocked + QQQ（若 spot 里有）：QQQ 跌幅 = 1.2 × SPY 跌幅（registry stress_set 口径）。"""
    sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
    if "QQQ" in spot:
        for x, (_, ds) in zip(sh, scen):
            x["QQQ"] = spot["QQQ"][t] * (1 - 1.2 * ds)
    return sh


@dataclass
class HedgeSpec:
    """X2：收盘按账本 delta 做空 h 倍的微型股指期货（每张 = mult 股 ETF，ETF 复权收盘变化代理），逐日现金结算。"""
    h: float
    dtab: dict
    comm: float
    ticks: float
    mult: dict = field(default_factory=lambda: {"IWM": 50, "SPY": 50})
    tick: dict = field(default_factory=lambda: {"IWM": 0.50, "SPY": 1.25})
    margin: dict = field(default_factory=lambda: {"IWM": 1000.0, "SPY": 2500.0})


@dataclass
class Result:
    dates: list
    equity: np.ndarray
    rows: list = field(default_factory=list)          # 逐日台账
    fills: list = field(default_factory=list)
    rejects: list = field(default_factory=list)
    b4_done: list = field(default_factory=list)
    cut: int = 0
    scen_rows: list = field(default_factory=list)


def run(P: SG.Panel, cal: list, capital: float, modules=(), costs: Costs = BASE, b4: B4Spec | None = None,
        interest: dict | None = None, stress: dict | None = None, hedge: HedgeSpec | None = None) -> Result:
    """modules: [(模块, 占总权益的份额)]；b4: 可选期权流；interest: {date: 年化利率小数} 或 None；
    stress: {"names": [...], "shocks": [{ticker: 跌幅, ...}, ...]}，逐日收盘记账户级情景损失。"""
    ix = P.ix
    eq = float(capital)
    cash = float(capital)
    shares = [dict() for _ in modules]                 # 每模块 {列号: 股数}
    pending = [dict() for _ in modules]
    res = Result(cal, np.zeros(len(cal)))
    shorts = []
    by_t0 = {}
    if b4 is not None:
        for tr in b4.trades:
            by_t0.setdefault(tr.t0, []).append(tr)
    etf_mv_prev = 0.0
    used = 0.0
    t_prev = None
    hn = {"IWM": 0, "SPY": 0}                          # 对冲合约（负 = 空）
    hlast = {}
    hcol = {s: P.tickers.index(s) for s in hn} if hedge is not None else {}
    for k, t in enumerate(cal):
        i = ix[t]
        o, c = P.open[i], P.close[i]
        cprev = P.close[i - 1] if i > 0 else c
        etf_flow = 0.0
        div = comm = slip = 0.0
        # 1. 除息
        for m, sh in enumerate(shares):
            for j, n in sh.items():
                d = P.div[j].get(t)
                if d and n:
                    cash += n * d
                    etf_flow += n * d
                    div += n * d
        # 2. 开盘成交
        mv_before = sum(n * cprev[j] for sh in shares for j, n in sh.items())
        opt_mv = sum(p.value for p in shorts)
        reserved = sum(p.u * p.tr.risk for p in shorts)
        orders = [(m, j, n) for m, pd in enumerate(pending) for j, n in pd.items() if n < 0] + \
                 [(m, j, n) for m, pd in enumerate(pending) for j, n in pd.items() if n > 0]
        for m, j, n in orders:
            if not np.isfinite(o[j]) or o[j] <= 0:            # 缺开盘价：拒单（卖单也不假装成交）
                res.rejects.append((t, modules[m][0].name, P.tickers[j], n, float("nan"), float("nan")))
                modules[m][0].rejected(j, n, i)
                continue
            px = costs.fill(o[j], n)
            cm = costs.commission(n)
            cost = n * px + cm
            if n > 0 and cost > cash + opt_mv - reserved + 1e-9:
                res.rejects.append((t, modules[m][0].name, P.tickers[j], n, cost, cash + opt_mv - reserved))
                modules[m][0].rejected(j, n, i)
                continue
            cash -= cost
            etf_flow -= cost
            comm += cm
            slip += abs(n) * abs(px - o[j])
            shares[m][j] = shares[m].get(j, 0) + n
            if shares[m][j] == 0:
                del shares[m][j]
            res.fills.append((t, modules[m][0].name, P.tickers[j], n, px, cm))
            modules[m][0].filled(j, n, i)
        pending = [dict() for _ in modules]
        etf_mv_open = sum(n * o[j] for sh in shares for j, n in sh.items())
        # 3. 期权旧仓
        day_pnl = 0.0
        if b4 is not None:
            keep = []
            for p in shorts:
                tr = p.tr
                while p.k < len(tr.dates) and tr.dates[p.k] <= t:
                    day_pnl += p.u * tr.pnl[p.k]
                    p.cum += tr.pnl[p.k]
                    p.k += 1
                if p.k < len(tr.dates) or tr.exit == "open":
                    keep.append(p)
                    continue
                cash += p.value
            shorts = keep
            used = sum(p.u * p.tr.risk for p in shorts)
            # 4. B4 新单
            todays = by_t0.get(t, [])
            eqB = (1.0 - b4.alpha) * eq
            sh_ = bk = None
            day_caps = b4.caps.get(t.weekday()) if isinstance(b4.caps, dict) else b4.caps
            x_caps = b4.extra_caps.get(t.weekday()) if (b4.extra_caps and day_caps is None
                                                        and any(tr.info.get("extra") for tr in todays)) else None
            if (day_caps is not None or x_caps is not None) and todays:
                sh_ = shocked2(b4.spot, t, b4.scen)
                bk = [sum(p.u * unit_payoff([(l.strike, l.qty) for l in p.tr.legs], x[b4.sym[p.tr.info["stream"]]])
                          for p in shorts) for x in sh_]
            for tr in todays:
                tcaps = day_caps if day_caps is not None else (x_caps if tr.info.get("extra") else None)
                if b4.frozen is not None and not tr.info.get("extra"):
                    u = b4.frozen.get(id(tr), 0.0)
                    if u <= 0:
                        continue
                    if sh_ is not None:
                        s = b4.sym[tr.info["stream"]]
                        bk = [b + u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for b, x in zip(bk, sh_)]
                    p = _Pos(tr, u)
                    cash -= u * (tr.cost0 + p.fee)
                    day_pnl += u * tr.pnl[0]
                    p.cum, p.k = tr.pnl[0], 1
                    used += u * tr.risk
                    res.b4_done.append((tr, u))
                    if len(tr.dates) > 1 or tr.exit == "open":
                        shorts.append(p)
                    else:
                        cash += p.value
                    continue
                u = np.floor(b4.risk_frac * tr.info.get("w", 1.0) * eqB / tr.risk)
                room = b4.max_util * eqB - used
                free = eq - etf_mv_open - used
                if free < room:
                    room = free
                if u * tr.risk > room:
                    u = np.floor(room / tr.risk)
                if sh_ is not None:
                    s = b4.sym[tr.info["stream"]]
                    pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh_]
                    if tcaps is not None:
                        v = cap_units(u, pay, bk, tcaps, eqB)
                        res.cut += v < u
                        u = v
                if u <= 0:
                    continue
                if sh_ is not None:
                    bk = [b + u * q for b, q in zip(bk, pay)]
                p = _Pos(tr, u)
                cash -= u * (tr.cost0 + p.fee)
                day_pnl += u * tr.pnl[0]
                p.cum, p.k = tr.pnl[0], 1
                used += u * tr.risk
                res.b4_done.append((tr, u))
                if len(tr.dates) > 1 or tr.exit == "open":
                    shorts.append(p)
                else:
                    cash += p.value
            used = sum(p.u * p.tr.risk for p in shorts)
        # 4b. 对冲：上一收盘的合约按今日复权收益结算，再按收盘账本 delta 重设
        hpnl = 0.0
        hcost = 0.0
        if hedge is not None:
            for s_, j in hcol.items():
                if hn[s_]:
                    hpnl += hn[s_] * hedge.mult[s_] * P.close[i - 1, j] * (P.adj[i, j] / P.adj[i - 1, j] - 1)
            from x2_hedge import book_delta
            D = book_delta([(p.tr, p.u) for p in shorts], t, hedge.dtab, hlast)
            tgt = {s_: -int(round(hedge.h * D[s_] / hedge.mult[s_])) for s_ in hn}
            need = sum(abs(v) * hedge.margin[s_] for s_, v in tgt.items())
            free_h = eq - etf_mv_open - used
            if need > max(free_h, 0.0) and need > 0:
                f = max(free_h, 0.0) / need
                tgt = {s_: -int(math.floor(abs(v) * f)) for s_, v in tgt.items()}
                res.cut += 0
                res.rejects.append((t, "hedge_margin_cut", "", need, free_h, f))
            for s_ in hn:
                hcost += abs(tgt[s_] - hn[s_]) * (hedge.comm + hedge.ticks * hedge.tick[s_])
            hn = tgt
            hpnl -= hcost
            cash += hpnl
        # 5. 收盘盯市
        etf_mv = sum(n * c[j] for sh in shares for j, n in sh.items())
        etf_pnl = etf_flow + etf_mv - mv_before
        intr = 0.0
        if interest is not None and t_prev is not None:
            free_prev = res.rows[-1]["free"]
            rate = interest.get(t_prev, 0.0)
            intr = rate * max(free_prev - 10_000.0, 0.0) * min(1.0, res.rows[-1]["equity"] / 100_000.0) * (t - t_prev).days / 360.0
            cash += intr
        eq += day_pnl
        eq += etf_pnl + intr + hpnl
        opt_mv = sum(p.value for p in shorts)
        row = {"date": t, "equity": eq, "cash": cash, "etf_mv": etf_mv, "opt_mv": opt_mv, "reserved": used,
               "free": eq - etf_mv - used, "opt_pnl": day_pnl, "etf_pnl": etf_pnl, "interest": intr, "div": div,
               "comm": comm, "slip": slip, "util": used / eq if eq > 0 else np.nan,
               "hedge_pnl": hpnl, "hedge_cost": hcost, "hedge_iwm": hn["IWM"], "hedge_spy": hn["SPY"],
               **{f"mv_{modules[m][0].name}": sum(n * c[j] for j, n in sh.items()) for m, sh in enumerate(shares)}}
        res.rows.append(row)
        res.equity[k] = eq
        if stress is not None:
            res.scen_rows.append(scenario_losses(t, shorts, shares, P, i, stress, b4, hn if hedge is not None else None))
        # 6. 下一开盘订单
        if k + 1 < len(cal):
            for m, (mod, frac) in enumerate(modules):
                if getattr(mod, "free_cash", False):          # X3：只用空闲现金（权益 − ETF 市值 − 价差最大亏损）
                    budget = frac * max(eq - etf_mv - used, 0.0)
                else:
                    budget = frac * eq
                pending[m] = mod.orders(i, budget, shares[m])
        etf_mv_prev = etf_mv
        t_prev = t
    return res


def scenario_losses(t, shorts, shares, P, i, stress, b4, hn=None):
    """账户级情景损失（美元）：B4 在场价差按 (IWM, SPY) 冲击的到期内在价值 + ETF 持仓按各自冲击的市值变化
    + 对冲合约（hn，负 = 空）按冲击的损益。冲击为正 = 下跌，负 = 上涨。"""
    out = []
    for shock in stress["shocks"]:
        v = 0.0
        if hn:
            for s_, n in hn.items():
                if n:
                    v -= n * 50 * P.close[i, P.tickers.index(s_)] * shock.get(s_, 0.0)
        if b4 is not None and shorts:
            x = {s: b4.spot[s][t] * (1 - shock.get(s, 0.0)) for s in b4.spot}
            v += sum(p.u * unit_payoff([(l.strike, l.qty) for l in p.tr.legs], x[b4.sym[p.tr.info["stream"]]]) for p in shorts)
        for sh in shares:
            for j, n in sh.items():
                v -= n * P.close[i, j] * shock.get(P.tickers[j], 0.0)
        out.append(v)
    return out


def reconcile(res: Result, tol: float = 1e-6) -> float:
    """现金 + ETF 市值 + 期权市值 = 权益（相对误差）。"""
    err = max(abs(r["cash"] + r["etf_mv"] + r["opt_mv"] - r["equity"]) / max(1.0, abs(r["equity"])) for r in res.rows)
    if err > tol:
        raise AssertionError(f"台账不平：{err}")
    return float(err)
