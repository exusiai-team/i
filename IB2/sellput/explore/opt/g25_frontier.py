"""G25：风险预算前沿——A4（IWM 1 天流宽 4%）按倍数放大，和 B 比。宽 4% 每张最大亏损只有宽 8% 的一半，100% 额度到很高倍数才顶住。
报：$25k / $1M（slip 0.5，现行门槛与 FOMC 规则）、IS / REP、bootstrap 回撤（按周重抽 5000 次）、跳空到期损益（u03 口径：中位结构，
周末组 = 周五开 + 周四开跨周末的流；周一组 = 周一开的流），不合成净值。"""
from __future__ import annotations

import numpy as np
import polars as pl

from bt import portfolio
from final import ENTRY, _sig, gen_trades
from g21_robust import bootstrap
from g_lib import report
from strategy import STREAMS, _A40, _B0, backtest_spec, fomc_ok

G = (0.03, 0.047, 0.06, 0.08)
MED = {}


def med(n):
    if n not in MED:
        from books import settle_prices
        s = STREAMS[n]; sp = backtest_spec(s); f = ENTRY[sp["entry"]]; S = settle_prices(s.sym)
        tr = [x for x in gen_trades(sp["cfg"]) if x.t0 in _sig() and f(_sig()[x.t0]) and x.t0 in S]
        MED[n] = tuple(np.median([v(x, S) for x in tr]) for v in (
            lambda x, S: 1 - x.legs[0].strike / S[x.t0], lambda x, S: (x.legs[0].strike - x.legs[1].strike) / S[x.t0],
            lambda x, S: -x.cost0 / 100 / S[x.t0]))
    return MED[n]


def loss_frac(n, g):
    otm, wid, cr = med(n); intr = min(max(g - otm, 0), wid)
    return max(intr - cr, -cr) / (wid - cr)


def run(w, notional):
    trs = []
    for n, rf in w.items():
        s = STREAMS[n]; sp = backtest_spec(s); f = ENTRY[sp["entry"]]
        for x in gen_trades(sp["cfg"]):
            if x.t0 in _sig() and f(_sig()[x.t0]) and fomc_ok(s, x.t0, x.legs[0].exp):
                x.info = {"w": rf / 0.1, "stream": n}; trs.append(x)
    cal = sorted({d for x in trs for d in x.dates})
    eq, _ = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=notional)
    return eq.with_columns(pl.col("equity") / notional)


def row(label, w):
    r25, r1m = report(run(w, 25_000)), report(run(w, 1_000_000))
    _, m = bootstrap(run(w, 25_000))
    wk = [-sum(rf * loss_frac(n, g) for n, rf in w.items() if STREAMS[n].weekday in (3, 4)) for g in G]
    mo = [-sum(rf * loss_frac(n, g) for n, rf in w.items() if STREAMS[n].weekday == 0) for g in G]
    print(f"{label:10s} $25k {r25['cagr']:6.1%}/{r25['dd']:6.1%} IS {r25['IS']:4.0%} REP {r25['REP']:4.0%} | $1M {r1m['cagr']:6.1%}/{r1m['dd']:6.1%}"
          f" | bootstrap 回撤 中位 {np.median(m):.0%} 95% {np.quantile(m, .05):.0%}"
          f" | 跳 −3/−4.7/−6/−8%：周末 {'/'.join(f'{x:.0%}' for x in wk)} 周一 {'/'.join(f'{x:.0%}' for x in mo)}", flush=True)


if __name__ == "__main__":
    row("B（现行）", {n: rf * 0.9 for n, rf in _B0.items()})
    for k in (1.1, 1.3, 1.5, 1.7, 1.9, 2.1):
        row(f"A4 ×{k:.1f}", {n: rf * k for n, rf in _A40.items()})
