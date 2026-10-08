"""U 口径下试错重测的公共层（u2_i1_*）：在 unified.run 的链条上加"逐流换平仓规则 / 开仓门槛 / 逐笔缩放 / 额外流 / 保护腿"。

问题：README 试错表里 362–366 行的方向（平仓规则、开仓门槛、加流、分散、日历……）都是旧口径下否的；要在 U（补缺口 + 补 2023-06-14 FOMC
+ 到期处理 + 整数张 + 6 个条件）上逐条再试。unified.run 只接受 trade_filter，换不了平仓规则，也加不了 QQQ / SPXW 之类的流，所以这里
复刻同一链条（R3.build → 过滤 → ER.adjust → portfolio），保证"不加任何变体时与 unified.run 逐位相同"（self_check 核对）。

做法
  Var       一个变体 = 平仓规则（作用于 H ≥ 2 的流）+ 开仓门槛 gate + 逐笔缩放 scale + 逐流止盈覆盖 tp_over；key 唯一，用来缓存逐笔交易。
  extra     额外流定义 {名: dict(sym, wd, H, delta, width, tp)}（面板里有的 IWM / SPY / QQQ / RUTW / SPXW / GLD …）。
  portfolio 复制 r3_gapaware.portfolio，只把尾部情景的冲击扩成多标的（IWM / RUTW 用 IWM 跌幅，SPY / SPXW 用 SPY 跌幅，QQQ = SPY × 1.25），
            并支持保护腿（info["hedge"]，按权益 × p 的权利金预算先买，计入尾部账本）。
  现金结算的 RUTW / SPXW 不收到期买回成本（与 U 对 RUTW 的处理一致）。
判定（把各笔记的验收规则落到 6 个 U 条件）：与同档基线逐条件比，年化更高且回撤不深 = 双优；6/6 才算过；账本尾部（周末 / 周一，同跌 3% / 4.7%）
最坏值不比基线深；邻域（robust.draws 40 次，$25k slip 0.5）Calmar 中位更高。三条都过才算替代。
"""
from __future__ import annotations

import math
import sys
from functools import lru_cache
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Callable

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import gapfill as GF
import r3_gapaware as R3
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

LIB = TR._lib()
S = LIB.S
CONDS = U.CONDS
EXPIRY = U.EXPIRY
CASH = ("RUTW", "SPXW")                 # 现金结算，不收到期买回成本
LOT = {"RUTW": 0.1}
EXTRA: dict = {}                        # 额外流定义，由各脚本在导入时注册
SAME = (0.03, 0.047)


@dataclass
class Var:
    key: str = "base"
    rule: Callable | None = None         # state -> bool，作用于 H ≥ 2 的流（覆盖其自带止盈）
    gate: Callable | None = None         # ctx dict -> bool（False = 不开），ctx: t0 p s slip cr sd
    scale: Callable | None = None        # ctx dict -> float，乘到该笔 w 上
    tp_over: dict = field(default_factory=dict)   # 流名 -> 止盈（None = 持有到期）
    rule_on: Callable | None = None      # sd -> bool，覆盖"H ≥ 2"的默认作用范围

    def plain(self) -> bool:
        return self.rule is None and self.gate is None and self.scale is None and not self.tp_over


def reg(name: str, sym: str, wd: int, H: int, delta: float, width: float, tp=None):
    EXTRA[name] = dict(sym=sym, wd=wd, H=H, delta=delta, width=width, tp=tp)


def sdef(name: str) -> dict:
    return EXTRA[name] if name in EXTRA else LIB.stream_def(name)


_SPOT = None


def spot() -> dict:
    global _SPOT
    if _SPOT is None:
        _SPOT = dict(U.spot())
        _SPOT["QQQ"] = {r["date"]: float(r["close"]) for r in C.yf_daily("QQQ").iter_rows(named=True)}
        _SPOT["SPXW"] = {r["date"]: float(r["close"]) for r in C.yf_daily("^GSPC").iter_rows(named=True)}
    return _SPOT


def shock(sym: str, di: float, ds: float) -> float:
    if sym in ("IWM", "RUTW"):
        return di
    return ds * 1.25 if sym == "QQQ" else ds


_CACHE: dict = {}


@lru_cache(maxsize=None)
def _days(sym):
    return tuple(sorted(spot()[sym]))


@lru_cache(maxsize=None)
def _rv20(t0, sym="IWM") -> float:
    sp = spot()[sym]
    import bisect
    ds = _days(sym)
    ds = ds[max(0, bisect.bisect_right(ds, t0) - 21):bisect.bisect_right(ds, t0)]
    if len(ds) < 21:
        return float("nan")
    r = np.diff(np.log([sp[d] for d in ds]))
    return float(r.std(ddof=1) * math.sqrt(252))


def stream_trades(sd: dict, name: str, var: Var, slip: float, gates) -> tuple:
    """一条流的逐笔交易。无覆盖时直接用 lib._trades（带缓存）；有覆盖时复刻其逻辑并加 gate / scale / rule。"""
    tp = var.tp_over[name] if name in var.tp_over else sd["tp"]
    on = var.rule_on(sd) if var.rule_on else sd["H"] >= 2
    use_rule = var.rule is not None and on
    if not use_rule and var.gate is None and var.scale is None:
        return LIB._trades(sd["sym"], sd["wd"], sd["H"], sd["delta"], sd["width"], tp, slip, gates)
    k = (sd["sym"], sd["wd"], sd["H"], sd["delta"], sd["width"], tp, var.key, slip, gates, use_rule)
    if k in _CACHE:
        return _CACHE[k]
    import g_lib
    sig = LIB._sig()
    fomc = LIB.FOMC_PATCHED if gates.basis == "patched" else LIB.FOMC_README
    rule = var.rule if use_rule else (None if tp is None else g_lib.tp_rule(tp))
    out = []
    for t0, p in sorted(g_lib.panel(sd["sym"]).get((sd["wd"], sd["H"], sd["delta"], sd["width"]), {}).items()):
        s = sig.get(t0)
        if s is None or (s["vix"] or 99) > gates.vix_max:
            continue
        if sd["wd"] == 4 and gates.ts_max is not None and not (s["ts"] is not None and s["ts"] < gates.ts_max):
            continue
        if gates.fomc and sd["H"] >= 2 and any(t0 < d <= p["E"] for d in fomc):
            continue
        x = g_lib.to_trade(p, rule, slip)
        if x is None:
            continue
        ctx = dict(t0=t0, p=p, s=s, slip=slip, sd=sd, cr=-x.cost0 / ((p["Ks"] - p["Kl"]) * 100), x=x)
        if var.gate is not None and not var.gate(ctx):
            continue
        sc = var.scale(ctx) if var.scale is not None else 1.0
        if sc <= 0:
            continue
        out.append(replace(x, info={"sc": sc}))
    _CACHE[k] = tuple(out)
    return _CACHE[k]


def build(weights: dict, slip: float, gates, var: Var, fill=True):
    out, sym = [], {}
    for n, rf in weights.items():
        if rf <= 0:
            continue
        d = sdef(n)
        sym[n] = d["sym"]
        for x in stream_trades(d, n, var, slip, gates):
            out.append(replace(x, info={"w": rf / 0.1 * x.info.get("sc", 1.0), "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in GF.FILL_SLOTS:
            t1 = GF.first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            m = n + "~rutw"
            sym[m] = "RUTW"
            rd = dict(d, sym="RUTW")
            for x in stream_trades(rd, n, var, slip, gates):
                if x.t0 < t1:
                    out.append(replace(x, info={"w": rf / 0.1 * x.info.get("sc", 1.0), "stream": m}))
    return out, sym


def adjust(tr, sym, slip):
    cash = [x for x in tr if sym[x.info["stream"]] in CASH]
    rest = [x for x in tr if sym[x.info["stream"]] not in CASH]
    adj = ER.adjust(rest, sym, slip, EXPIRY)
    keep = {id(x): y for x, y in zip(rest, adj)}
    return [keep[id(x)] if id(x) in keep else x for x in tr]


def portfolio(trades, cal, notional, sym_of, scen, caps, p_hedge=0.0):
    import tail
    sp = spot()
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(notional)
    open_pos, rows, done = [], [], []
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        todays = sorted(todays, key=lambda z: not z.info.get("hedge", False))      # 保护腿先买（稳定排序，其余流顺序不变）
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        syms = {sym_of[tr.info["stream"]] for tr, _, _ in open_pos} | {sym_of[tr.info["stream"]] for tr in todays}
        if day_caps is not None and todays:
            sh = [{s: sp[s][t] * (1 - shock(s, di, ds)) for s in syms} for di, ds in scen]
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            s = sym_of[tr.info["stream"]]
            q = LOT.get(s, 1.0)
            if tr.info.get("hedge"):
                u = math.floor(p_hedge * eq / tr.risk + 1e-9)
                room = eq - used
                if u * tr.risk > room:
                    u = math.floor(room / tr.risk + 1e-9)
                if u <= 0:
                    continue
                if sh is not None:
                    pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                    book = [b + u * p for b, p in zip(book, pay)]
                day_pnl += u * tr.pnl[0]
                used += u * tr.risk
                done.append((tr, float(u)))
                open_pos.append((tr, float(u), 1))
                continue
            u = math.floor(0.1 * tr.info["w"] * eq / tr.risk / q + 1e-9) * q
            room = eq - used
            if u * tr.risk > room:
                u = math.floor(room / tr.risk / q + 1e-9) * q
            if sh is not None:
                pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                for p, b, c in zip(pay, book, day_caps):
                    if p < 0:
                        u = min(u, math.floor((c * eq + b) / -p / q + 1e-9) * q)
                u = max(u, 0.0)
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)]), done


def run(weights, scen, caps, slip=0.5, capital=25_000, var: Var | None = None, tfilter=None, expiry=True, gates=None,
        extra_trades=None, p_hedge=0.0, cal=None):
    """与 unified.run 同链条；extra_trades(slip) -> (trades, sym) 追加自建交易（保护腿、SPXW 价差等）。"""
    var = var or Var()
    g = LIB.Gates(basis="patched", **(gates or {}))
    tr, sym = build(weights, slip, g, var)
    if tfilter is not None:
        tr = [x for x in tr if tfilter(x)]
    if extra_trades is not None:
        et, es = extra_trades(slip)
        tr = tr + et
        sym = {**sym, **es}
    if expiry:
        tr = adjust(tr, sym, slip)
    eq, done = portfolio(tr, cal or LIB.CAL, capital, sym, scen, caps, p_hedge)
    return eq.with_columns(pl.col("equity") / capital), done, sym


def tier_spec(t: str):
    return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t)


def self_check():
    """不加变体时与 unified.run_tier 逐位相同。"""
    for t in ("C80G", "B4G", "A5"):
        w, sc, cp = tier_spec(t)
        a, _, _ = run(w, sc, cp)
        b, _, _ = U.run_tier(t)
        assert np.allclose(a["equity"].to_numpy(), b["equity"].to_numpy(), rtol=0, atol=1e-12), t
    return True


def metrics(eq) -> dict:
    return {k: float(v) for k, v in LIB.metrics(eq).items()}


def book_worst2(done, cal, sym, eq_prev, wd, scen=((0.03, 0.03), (0.047, 0.047))):
    """周 wd 开仓日、新单入账后全账本（含在场旧仓）在同跌情景下的到期内在价值 / 上一日权益（取历史最小）。"""
    import tail
    sp = spot()
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    live, worst = [], [0.0] * len(scen)
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t in by:
            live += by[t]
            if t.weekday() != wd:
                continue
            syms = {sym[tr.info["stream"]] for tr, _ in live}
            sh = [{s: sp[s][t] * (1 - shock(s, di, ds)) for s in syms} for di, ds in scen]
            for j, x in enumerate(sh):
                v = sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for tr, u in live)
                worst[j] = min(worst[j], v / eq_prev[t])
    return worst


def cond_row(label, w, scen, caps, cond, var=None, ledger=False, **kw) -> dict:
    slip, cap = cond
    eq, done, sym = run(w, scen, caps, slip, cap, var, **kw)
    m = metrics(eq)
    v = eq["equity"].to_numpy() * cap
    r = v[1:] / v[:-1] - 1
    out = dict(label=label, slip=slip, capital=cap, n=len(done), worst_day=float(r.min()), **m)
    if ledger:
        prev = dict(zip(LIB.CAL, np.concatenate([[cap], v[:-1]])))
        for wd, nm in ((0, "mon"), (4, "wkd")):
            a, b = book_worst2(done, LIB.CAL, sym, prev, wd)
            out[nm + "3"], out[nm + "47"] = a, b
    return out


def dual(df: pl.DataFrame, base: str, label: str) -> dict:
    """label 相对 base 在 6 个条件上的配对比较。"""
    a = df.filter(pl.col("label") == label)
    b = df.filter(pl.col("label") == base)
    j = a.join(b, on=["slip", "capital"], suffix="_b")
    n = int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
    main = a.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
    return dict(label=label, dual=n, d_cagr=float((j["cagr"] - j["cagr_b"]).median()),
                d_dd=float((j["dd"] - j["dd_b"]).median()), cagr=main["cagr"], dd=main["dd"], calmar=main["calmar"],
                REP=main["REP"], n_trades=main["n"], med_calmar=float(a["calmar"].median()),
                med_calmar_b=float(b["calmar"].median()))
