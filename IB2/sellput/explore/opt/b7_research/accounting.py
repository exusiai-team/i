"""研究会计（2026-09-29 重审）：完整股票交易日日历 + 逐日台账 + 短仓/保护腿同账户组合。

纠正 protection.overlay 的两处漏账：① 开仓日不在基线 688 日历里的保护腿整笔被跳过；② 损益日不在日历里的被丢弃。
这里日历 = 本地 IWM 日线在 [CAL_START, CAL_END] 的全部交易日（831 天）；任何持仓的损益日不在日历里、或日历内
持仓缺报价，都显式报错（strict），不当零处理。样本末仍未平的仓按 CAL_END 当天 mid 盯市、记为未实现，之后的损益不计。

两种组合模式（不要混用结论）：
  frozen  归因诊断：短仓张数冻结为基线成交，只修保护腿的现金流与日期；不可交易，不作候选。
  exec    可执行组合：同一账户，短仓按 tail.portfolio_tail 规则用组合权益定仓（保护腿不进尾部预算、不释放短仓预算），
          保护腿按上一日组合权益 × 预算定整数张，且与短仓共用 max_util × 权益 的现金/风险额度（短仓先占）。
budget=0 / 无保护腿时 exec 与 tail.portfolio_tail 逐位一致（test_b7 覆盖）。
决定与证据：.agents/notes/implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from tail import cap_units, shocked, unit_payoff  # noqa: E402

FEE = 0.65          # 每张每腿，与 books.FEE 缺省、protection 同口径
LEDGER = ("date", "equity", "cash", "short_value", "prot_value", "short_pnl", "prot_pnl",
          "prot_buy", "prot_sell", "prot_fee", "prot_slip", "short_fee", "realized", "unrealized", "prot_units_open")


def stock_calendar(off, start=None, end=None) -> list:
    import gate_lib as gl
    lo, hi = start or gl.CAL_START, end or gl.CAL_END
    return [d for d in off.yf_daily("IWM")["date"].to_list() if lo <= d <= hi]


class _Pos:
    """一笔持仓的台账状态。每组：开仓现金 −(cost0+fee_side)；持有期市值 cost0+fee_side+累计pnl；平仓现金 = 平仓日市值。"""
    __slots__ = ("tr", "u", "k", "cum", "fee", "prot")

    def __init__(self, tr, u, prot):
        self.tr, self.u, self.k, self.cum, self.prot = tr, u, 0, 0.0, prot
        self.fee = FEE * sum(abs(l.qty) for l in tr.legs)

    @property
    def value(self):
        return self.u * (self.tr.cost0 + self.fee + self.cum)


class GapError(RuntimeError):
    pass


def simulate(trades, cal, risk_frac, capital, spot, sym_of, scen=(), caps=None, max_util=1.0,
             prot=(), budget=0.0, frozen=None, strict=True, prot_in_book=False, extra_scen=(), extra_caps=None):
    """返回 dict(eq=DataFrame[date, equity, util], ledger=DataFrame, done, prot_done, cut, prot_cut, open_end)。

    frozen：None → exec 模式；否则 {id(trade): units} 冻结短仓张数（归因诊断）。
    prot：保护腿 Trade 列表（每组 pnl/dates，risk=借方）；budget：每笔借方占上一日组合权益的比例。"""
    calset = set(cal)
    if strict:
        for tr in (*trades, *prot):
            if cal[0] <= tr.t0 <= cal[-1] and tr.t0 not in calset:
                raise GapError(f"开仓日不在日历：{tr.t0}")
            bad = [d for d in tr.dates if cal[0] <= d <= cal[-1] and d not in calset]
            if bad:
                raise GapError(f"损益日不在日历：{bad[:3]}")
    by_t0, prot_t0 = {}, {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    for tr in prot:
        prot_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    cash = float(capital)
    realized = 0.0
    shorts, prots = [], []
    rows, led, done, pdone = [], [], [], []
    cut = pcut = 0
    for t in cal:
        day_pnl = 0.0
        acc = dict.fromkeys(("short_pnl", "prot_pnl", "prot_buy", "prot_sell", "prot_fee", "prot_slip", "short_fee"), 0.0)
        for book, key in ((shorts, "short"), (prots, "prot")):
            keep = []
            for p in book:
                tr = p.tr
                while p.k < len(tr.dates) and tr.dates[p.k] <= t:
                    x = p.u * tr.pnl[p.k]
                    day_pnl += x
                    acc[key + "_pnl"] += x
                    p.cum += tr.pnl[p.k]
                    p.k += 1
                if p.k < len(tr.dates) or tr.exit == "open":
                    keep.append(p)
                    continue
                v = p.value                                   # 平仓：市值转现金
                cash += v
                realized += p.u * p.cum
                if tr.exit != "expiry":
                    acc[key + "_fee"] += p.u * p.fee
                if key == "prot":
                    acc["prot_sell"] += v + p.u * p.fee       # 卖出收入（佣金前）
                    acc["prot_slip"] += p.u * tr.info.get("slip_close", 0.0)
            book[:] = keep
        used = sum(p.u * p.tr.risk for p in shorts)
        todays = by_t0.get(t, [])

        def buy_prot():
            nonlocal cash, day_pnl, pcut
            for tr in prot_t0.get(t, []) if budget > 0 else ():
                u = float(np.floor(budget * eq / tr.risk))
                if frozen is None:
                    room = max_util * eq - used - sum(p.u * p.tr.risk for p in prots)
                    if u * tr.risk > room:
                        u, pcut = float(np.floor(max(room, 0.0) / tr.risk)), pcut + 1
                if u <= 0:
                    continue
                p = _Pos(tr, u, True)
                cash -= u * (tr.cost0 + p.fee)
                acc["prot_buy"] += u * tr.cost0
                acc["prot_fee"] += u * p.fee
                acc["prot_slip"] += u * tr.info.get("slip_open", 0.0)
                x = u * tr.pnl[0]
                day_pnl += x
                acc["prot_pnl"] += x
                p.cum, p.k = tr.pnl[0], 1
                pdone.append((tr, u))
                prots.append(p)

        if prot_in_book:                    # P5：保护腿先买，其情景内在价值计入尾部账本（可释放短仓预算）
            buy_prot()

        def book_on(shk):
            v = [sum(p.u * unit_payoff([(l.strike, l.qty) for l in p.tr.legs], x[sym_of[p.tr.info["stream"]]])
                     for p in shorts) for x in shk]
            if prot_in_book:
                v = [b + sum(p.u * unit_payoff([(l.strike, l.qty) for l in p.tr.legs], x["IWM"]) for p in prots)
                     for b, x in zip(v, shk)]
            return v

        sh = bk = sh2 = bk2 = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if frozen is None and day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            bk = book_on(sh)
        if frozen is None and extra_scen and todays:     # J3c：每天都加的浅跌账本上限
            sh2 = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, extra_scen)
            bk2 = book_on(sh2)
        for tr in todays:
            if frozen is not None:
                u = frozen.get(id(tr), 0.0)
            else:
                u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
                room = max_util * eq - used - sum(p.u * p.tr.risk for p in prots)
                if u * tr.risk > room:
                    u = np.floor(room / tr.risk)
                if sh is not None:
                    s = sym_of[tr.info["stream"]]
                    pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                    v = cap_units(u, pay, bk, day_caps, eq)
                    cut += v < u
                    u = v
                if sh2 is not None:
                    s = sym_of[tr.info["stream"]]
                    pay2 = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh2]
                    v = cap_units(u, pay2, bk2, extra_caps, eq)
                    cut += v < u
                    u = v
            if u <= 0:
                continue
            if sh is not None:
                bk = [b + u * p for b, p in zip(bk, pay)]
            if sh2 is not None:
                bk2 = [b + u * p for b, p in zip(bk2, pay2)]
            p = _Pos(tr, u, False)
            cash -= u * (tr.cost0 + p.fee)
            acc["short_fee"] += u * p.fee
            x = u * tr.pnl[0]
            day_pnl += x
            acc["short_pnl"] += x
            p.cum, p.k = tr.pnl[0], 1
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1 or tr.exit == "open":
                shorts.append(p)
            else:
                cash += p.value
                realized += u * p.cum
        if not prot_in_book:
            buy_prot()
        eq += day_pnl
        used = sum(p.u * p.tr.risk for p in shorts)
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
        sv = sum(p.value for p in shorts)
        pv = sum(p.value for p in prots)
        unreal = sum(p.u * p.cum for p in (*shorts, *prots))
        led.append((t, eq, cash, sv, pv, acc["short_pnl"], acc["prot_pnl"], acc["prot_buy"], acc["prot_sell"],
                    acc["prot_fee"], acc["prot_slip"], acc["short_fee"], realized, unreal, sum(p.u for p in prots)))
    open_end = [(p.tr, p.u, p.prot) for p in (*shorts, *prots)]
    eqdf = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    ledger = pl.DataFrame(led, orient="row", schema=[("date", pl.Date)] + [(c, pl.Float64) for c in LEDGER[1:]])
    return {"eq": eqdf, "ledger": ledger, "done": done, "prot_done": pdone, "cut": cut, "prot_cut": pcut,
            "open_end": open_end}


def reconcile(res, capital, tol=1e-6) -> float:
    """台账三条恒等式：现金 + 市值 = 权益；权益变化 = 分项损益之和；已实现 + 未实现 = 权益 − 初始资金。返回最大误差。"""
    L = res["ledger"]
    eq = L["equity"].to_numpy()
    e1 = np.abs(L["cash"].to_numpy() + L["short_value"].to_numpy() + L["prot_value"].to_numpy() - eq).max()
    d = np.diff(np.concatenate([[capital], eq]))
    e2 = np.abs(L["short_pnl"].to_numpy() + L["prot_pnl"].to_numpy() - d).max()
    e3 = np.abs(L["realized"].to_numpy() + L["unrealized"].to_numpy() - (eq - capital)).max()
    err = float(max(e1, e2, e3))
    if err > tol * max(1.0, np.abs(eq).max()):
        raise AssertionError(f"台账不平：{e1}, {e2}, {e3}")
    return err


def trade_ledger_check(res, cal) -> float:
    """每笔累计损益（截至日历末）= 台账里它贡献的逐日损益之和：用 done/prot_done 重算短仓与保护腿分项总和对账。"""
    L = res["ledger"]
    end = cal[-1]
    s = sum(u * tr.pnl[[i for i, d in enumerate(tr.dates) if d <= end]].sum() for tr, u in res["done"])
    p = sum(u * tr.pnl[[i for i, d in enumerate(tr.dates) if d <= end]].sum() for tr, u in res["prot_done"])
    return float(max(abs(s - L["short_pnl"].sum()), abs(p - L["prot_pnl"].sum())))


def window(ledger: pl.DataFrame, peak, trough) -> dict:
    """区间损益统一口径 H(谷底) − H(峰值)：含区间前开仓的盯市变化，不含谷底之后。"""
    L = ledger.sort("date")
    out = {}
    for c in ("short_pnl", "prot_pnl", "prot_buy", "prot_fee", "prot_slip"):
        H = L[c].cum_sum()
        dates = L["date"].to_list()
        out[c] = float(H[dates.index(trough)] - H[dates.index(peak)])
    return out


def peak_trough(dates, equity):
    v = np.asarray(equity)
    dd = v / np.maximum.accumulate(v) - 1
    t = int(dd.argmin())
    p = int(v[:t + 1].argmax())
    return dates[p], dates[t], float(dd[t])
