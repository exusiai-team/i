"""方向 2：组合状态驱动的旧仓退出（只测 iwm_fri2：周五开、周二到期，周一是持仓日，同日有周一新流抢尾部预算）。

portfolio_exit = tail.portfolio_tail 的逐行拷贝 + 每个交易日开新单前的旧仓退出钩子。policy=None 与 portfolio_tail 逐位一致。
提前平仓价 = 该日收盘盘口 mid ∓ slip×半价差（bt.Book.path 的 close 数组），另付 realize 同口径的平仓佣金。
决策只用平仓当天收盘可得的信息：旧仓自己的盘口、账本、当日待开新单的盘口与尾部占用；不看旧仓之后的价格。

预注册变体（不超过 4 个）：
  E1 monitor   只记录，不改行为（区分风险监控价值与交易规则价值）
  E2 thin15_bind  周一，旧仓剩余可赚 ≤ 15% 开仓权利金，且当天不平会让新单被预算削减 → 平
  E3 thin30_bind  同 E2，阈值 30%
  E4 thin15_all   周一，旧仓剩余可赚 ≤ 15% 开仓权利金就平，不看预算是否吃紧（对照：状态触发是否有额外价值）
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path[:0] = [str(OPT), str(HERE)]

import strat  # noqa: E402
from tail import cap_units, shocked, unit_payoff  # noqa: E402

FEE_LEG = 0.65
PATHS: dict = {}          # (slip, t0, exp, ks, kl) -> Book.path 结果（mark / close / dates）


def _key(slip, tr):
    return (slip, tr.t0, tr.legs[0].exp, tr.legs[0].strike, tr.legs[1].strike)


def gen_with_paths(b, cfg, slip):
    """selection.gen_trades 的原规则版本，同时把每笔的路径存进 PATHS。"""
    out = []
    for t in b.dates:
        legs = strat.build(b, t, cfg["spec"])
        tr = b.open(t, legs) if legs else None
        if tr is None or tr.cost0 >= 0:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        x = b.realize(tr, P, **cfg["rule"])
        x.info = {}
        PATHS[_key(slip, x)] = P
        out.append(x)
    return out


def provider(off, streams=("iwm_fri2",)):
    """让 off.load_streams 里指定流（IWM 或 SPY）的交易同时登记路径（交易本身与缓存逐位一致）。"""
    import selection as sel
    orig = off.gen_trades_cached
    import strategy as S
    wanted = {(S.STREAMS[n].sym, repr(sorted(S.backtest_spec(S.STREAMS[n])["cfg"]["spec"].items()))) for n in streams}
    books, memo = {}, {}

    def cached(cfg, slip=0.5):
        k = (cfg["sym"], repr(sorted(cfg["spec"].items())))
        if k not in wanted:
            return orig(cfg, slip)
        if (k, slip) not in memo:
            if (cfg["sym"], slip) not in books:
                books[(cfg["sym"], slip)] = sel.load_iwm_book(off, slip, cfg["sym"])
            memo[(k, slip)] = gen_with_paths(books[(cfg["sym"], slip)], cfg, slip)
        return list(memo[(k, slip)])

    return cached


def _cap(qty, pay, book, caps, equity, fractional):
    if not fractional:
        return cap_units(qty, pay, book, caps, equity)
    for p, b, c in zip(pay, book, caps):
        if p < 0:
            qty = min(qty, (c * equity + b) / -p)
    return max(float(qty), 0.0)


def portfolio_exit(trades, cal, risk_frac, integer_notional, spot, sym_of, scen=(), caps=None, max_util=1.0,
                   policy=None, slip=0.5, log=None, fractional=False, order=None):
    """policy(ctx) -> bool，对每个候选旧仓调用；ctx 字段见下。返回 (eq, done, cut, exits)。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(integer_notional)
    open_pos, rows, done, cut, exits = [], [], [], 0, 0
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        todays = by_t0.get(t, [])
        if order is not None and len(todays) > 1:      # 当日新单的抢额度顺序（只用开仓当天的报价）
            todays = order(todays)
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        sh = None
        if day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)

        def state(op):
            used_ = sum(u * tr.risk for tr, u, _ in op)
            book_ = None if sh is None else [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                                                for tr, u, _ in op) for x in sh]
            return used_, book_

        def place(op, used, book, commit):
            """按当前旧仓试排今天的新单，返回 (被预算/额度削减的笔数, 新单张数列表)；commit 时才真正写账。"""
            n_cut, us, dp = 0, [], 0.0
            for tr in todays:
                fl = (lambda v: v) if fractional else np.floor       # fractional=True：连续松弛上界，不可执行
                u = fl(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
                room = max_util * eq - used
                if u * tr.risk > room:
                    u = fl(room / tr.risk)
                if sh is not None:
                    s = sym_of[tr.info["stream"]]
                    pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                    v = _cap(u, pay, book, day_caps, eq, fractional)
                    n_cut += v < u
                    u = v
                us.append(u)
                if u <= 0:
                    continue
                if sh is not None:
                    book = [b + u * p for b, p in zip(book, pay)]
                used += u * tr.risk
                dp += u * tr.pnl[0]
            return n_cut, us, dp

        used, book = state(open_pos)
        if policy is not None and open_pos and todays:
            # 旧仓可平候选：有登记路径的、t 日有 pnl 且之后仍在场（open_pos 里的 k 已越过 t）
            cands = []
            for i, (tr, u, k) in enumerate(open_pos):
                P = PATHS.get((slip, tr.t0, tr.legs[0].exp, tr.legs[0].strike, tr.legs[1].strike))
                if P is None or tr.dates[k - 1] != t:
                    continue
                j = k - 1                                     # t 在 P["dates"] 里的下标（pnl[k-1] 是 t 日）
                cands.append((i, tr, u, P, j))
            if cands:
                n_cut, _, _ = place(open_pos, used, book, False)
                def trial(closing, _op=open_pos):
                    rest = [x for n, x in enumerate(_op) if n not in closing]
                    u_, b_ = state(rest)
                    c_, us_, _ = place(rest, u_, b_, False)
                    return c_, float(sum(us_))
                def trial_us(closing, _op=open_pos):          # 同 trial，但返回每笔新单的试排张数（按净价值比较用）
                    rest = [x for n, x in enumerate(_op) if n not in closing]
                    u_, b_ = state(rest)
                    return place(rest, u_, b_, False)[1]
                ctx = dict(t=t, cands=cands, binding=n_cut > 0, todays=todays, equity=eq, trial=trial, trial_us=trial_us)
                closing = policy(ctx)
                if closing:
                    for i, tr, u, P, j in cands:
                        if i not in closing:
                            continue
                        fee = FEE_LEG * 2
                        day_pnl += u * (P["close"][j] - fee - P["mark"][j - 1]) - u * tr.pnl[j]
                        exits += 1
                    # 旧仓 pnl 已在上面的循环按原路径累加到今天（含 tr.pnl[j]，被上面的差值替换）；之后不再持有
                    open_pos = [(tr, u, k) for n, (tr, u, k) in enumerate(open_pos) if n not in closing]
                    used, book = state(open_pos)
        n_cut, us, dp = place(open_pos, used, book, True)
        cut += n_cut
        for tr, u in zip(todays, us):
            if u <= 0:
                continue
            day_pnl += u * tr.pnl[0]
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut, exits
