"""U03：定稿档位的尾部——到期损益公式（样本中位结构）× 真实历史跳空频率（2000 年以来 IWM/SPY，开仓日 VIX ≤ 30）。不合成净值。"""
import numpy as np, polars as pl
from books import settle_prices
from final import gen_trades, ENTRY, _sig
from strategy import STREAMS, TIERS, backtest_spec
from data import yf_daily
med = {}
for n, s in STREAMS.items():
    sp = backtest_spec(s); f = ENTRY[sp["entry"]]; S = settle_prices(s.sym)
    tr = [x for x in gen_trades(sp["cfg"]) if x.t0 in _sig() and f(_sig()[x.t0]) and x.t0 in S]
    if not tr: continue
    otm = np.median([1 - x.legs[0].strike / S[x.t0] for x in tr]); wid = np.median([(x.legs[0].strike - x.legs[1].strike) / S[x.t0] for x in tr])
    cr = np.median([-x.cost0 / 100 / S[x.t0] for x in tr])
    med[n] = (otm, wid, cr)
    print(f"{n:11s} 短腿价外中位 {otm:.2%}  宽 {wid:.2%}  权利金 {cr:.3%} 现价")
def loss_frac(n, drop):   # 标的跌 drop（正数）时到期亏损占最大亏损比例
    otm, wid, cr = med[n]; intr = min(max(drop - otm, 0), wid)
    return max(intr - cr, -cr) / (wid - cr)
print("\n到期损益公式：同一跳空下账户亏损（各流按档位单笔风险相加；周五开的流同时在场）")
for tier, w in TIERS.items():
    for label, day in (("周末（周五开的流 + 周四开跨周末的流）", {4, 3}), ("周一→周二/周三", {0})):
        ns = [n for n in w if STREAMS[n].weekday in day]
        row = []
        for d in (0.02, 0.03, 0.047, 0.06, 0.08, 0.10):
            row.append(f"跌{d:.1%}→{-sum(w[n] * loss_frac(n, d) for n in ns):+.0%}")
        print(f"  {tier} {label}: " + "  ".join(row))
print("\n真实历史（yfinance 不复权收盘）：开仓日 VIX ≤ 30 时的跌幅分布")
vix = dict(zip(*yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
for sym in ("IWM", "SPY"):
    d = yf_daily(sym).filter(pl.col("date") >= pl.date(2000, 6, 1)).select("date", "close")
    dates, c = d["date"].to_list(), d["close"].to_numpy()
    for lab, wd, h in (("周五→下一交易日", 4, 1), ("周一→下一交易日", 0, 1), ("周一→第2个交易日", 0, 2)):
        r = [(c[i + h] / c[i] - 1, dates[i]) for i in range(len(c) - h) if dates[i].weekday() == wd and vix.get(dates[i], 99) <= 30
             and (dates[i + h] - dates[i]).days <= (3 if wd == 4 else h)]
        v = np.array([x for x, _ in r]); worst = sorted(r)[:3]
        print(f"  {sym} {lab}: n={len(v)} 跌≥3% {np.sum(v <= -0.03)} 次，≥4% {np.sum(v <= -0.04)} 次，≥5% {np.sum(v <= -0.05)} 次；最差 {[(f'{x:.1%}', str(t)) for x, t in worst]}")
