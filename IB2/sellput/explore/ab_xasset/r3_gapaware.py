"""U 引擎的成交构建与账户循环（unified.run 用；原 R3 重配研究的公共部分，研究变体已移除，见 2026-10-08 的代码清理笔记）。

  build      各流的真实成交；IWM 周一 / 周二 / 周三到期挂牌前的流（gapfill.FILL_SLOTS）在 IWM 当天没有这笔时用同一指数 RUTW 同参数的成交补位，
             单独成流、紧跟原流抢额度（U 原窗口只补得到周二）。
  portfolio  账户循环：上一日权益定仓、整数张（lot 覆盖取整单位，U 的 RUTW 补位按 0.1 张）、在场最大亏损 ≤ 100% 权益、
             周五 / 周一（及按档位的其他星期）开仓前按尾部情景与上限削减新单；cash 钩子记现金利息（u3_cash.py）。
"""
from __future__ import annotations

import math
from dataclasses import replace

import polars as pl

import gapfill as GF
import transfer as TR

MON_TUE = ("iwm_mon1", "iwm_mon1_w4")


def build(weights: dict, slip: float, gates, fill: bool):
    lib = TR._lib()
    out, sym = [], {}
    for n, rf in weights.items():
        if rf <= 0:
            continue
        d = lib.stream_def(n)
        sym[n] = d["sym"]
        for x in lib.trades_of(d, slip, gates):
            out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in GF.FILL_SLOTS:
            t1 = GF.first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            have = TR.panel("IWM")[(d["wd"], d["H"], d["delta"], d["width"])]
            m = n + "~rutw"
            sym[m] = "RUTW"
            for x in lib.trades_of(d, slip, gates, "RUTW"):
                if x.t0 < t1 and x.t0 not in have:
                    out.append(replace(x, info={"w": rf / 0.1, "stream": m}))
    return out, sym


def portfolio(trades, cal, notional, spot, sym_of, scen, caps, lot, cash=None, size=None, cap_scale=None, trade_scale=None,
              priority=None):
    """GF.portfolio_tail，只把 RUTW 补位单的取整单位换成 lot[sym]（$25k 用 0.1 张 ≈ 1 张 IWM）。
    cash(t_prev, t, eq) → 美元：上一收盘到今天收盘之间的现金利息，记进今天的损益（缺省 None = U，不算利息）。
    size(t, eq, peak) → 当天新单的定仓倍数（peak = 到上一收盘为止的最高权益；缺省 None = 1）。
    cap_scale(t) → 与 scen 等长的倍数，当天的尾部上限逐情景乘上它（intraday/s25_capvol.py；缺省 None = 不变）。
    trade_scale(tr) → 这一笔的定仓倍数，只用开仓时已知的量（intraday/e1_account.py；缺省 None = 不变）。
    priority(tr, pay, caps) → 当天有尾部上限时新单抢额度的优先级（大的先抢；pay = 每张在各情景下的到期盈亏，caps = 当天上限；
                              intraday/e7_alloc.py；缺省 None = 按开仓时点 / 列出顺序）。"""
    import tail
    from common import W
    by_t0 = {}
    for tr in trades:
        if tr.t0 <= W.LAST_OPEN:          # 之后开的单数据不够结清（explore/windows.py）；unified.run、isim.run 都经过这里
            by_t0.setdefault(tr.t0, []).append(tr)
    eq = peak = float(notional)
    open_pos, rows, done = [], [], []
    t_prev = None
    for t in cal:
        day_pnl, keep = 0.0, []
        if cash is not None and t_prev is not None:
            day_pnl += cash(t_prev, t, eq)
        t_prev = t
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if cap_scale is not None and day_caps is not None:
            day_caps = tuple(c * m for c, m in zip(day_caps, cap_scale(t)))
        mult = 1.0 if size is None else size(t, eq, peak)
        if day_caps is not None and todays:
            sh = [{"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds), "RUTW": spot["RUTW"][t] * (1 - di)}
                  for di, ds in scen]
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        if priority is not None and sh is not None:
            todays = sorted(todays, key=lambda x: -priority(
                x, [tail.unit_payoff([(l.strike, l.qty) for l in x.legs], y[sym_of[x.info["stream"]]]) for y in sh], day_caps))
        for tr in todays:
            s = sym_of[tr.info["stream"]]
            q = lot.get(s, 1.0)
            m = mult if trade_scale is None else mult * trade_scale(tr)
            u = math.floor(m * 0.1 * tr.info["w"] * eq / tr.risk / q + 1e-9) * q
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
        peak = max(peak, eq)
        rows.append((t, eq))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)]), done


_SPOT = None
