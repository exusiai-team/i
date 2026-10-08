"""U02：核心结构“全部亏满”的历史频率。样本内的真实行权价距离 + 1990 年以来真实 SPX 路径，分开报告，不合成资金曲线。"""
import numpy as np, polars as pl
from data import yf_daily
from final import gen_trades
from books import settle_prices
cfg = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.08)}, "rule": {"tp": 0.5}}
S = settle_prices("SPXW")
tr = gen_trades(cfg)
otm = np.array([1 - x.legs[0].strike / S[x.t0] for x in tr if x.t0 in S])
lng = np.array([1 - x.legs[1].strike / S[x.t0] for x in tr if x.t0 in S])
print(f"样本内（2023-06→2026-09，真实盘口）短腿价外距离：中位 {np.median(otm):.1%}，5%-95% 分位 {np.quantile(otm,.05):.1%}–{np.quantile(otm,.95):.1%}")
print(f"长腿价外距离（到这里亏满）：中位 {np.median(lng):.1%}，5%-95% 分位 {np.quantile(lng,.05):.1%}–{np.quantile(lng,.95):.1%}")
spx = yf_daily("^GSPC").filter(pl.col("date") >= pl.date(1990, 1, 1))
c = spx["close"].to_numpy(); d = spx["date"].to_list()
N = 21   # 约 30 个日历日
r = c[N:] / c[:-N] - 1
for thr in (np.median(otm), np.median(lng), 0.12, 0.16, 0.20):
    hit = r < -thr
    # 合并相邻窗口为“事件”
    ev, last = [], -99
    for i in np.where(hit)[0]:
        if i - last > N: ev.append(d[i])
        last = i
    print(f"1990 年以来 21 个交易日跌幅 > {thr:.1%}：{hit.mean():.2%} 的入场日，独立事件 {len(ev)} 次：{[str(x)[:7] for x in ev]}")

print("\n=== 入场日 SPX 相对 200 日均线（真实 1990+ 数据）===")
ma = pl.Series(c).rolling_mean(200).to_numpy()
above = (c > ma)[:-N]
valid = ~np.isnan(ma[:-N])
for thr in (0.065, 0.12, 0.149, 0.20):
    for lab, m in (("均线上方", above & valid), ("均线下方", ~above & valid)):
        hit = (r < -thr) & m
        ev, last = [], -99
        for i in np.where(hit)[0]:
            if i - last > N: ev.append(str(d[i])[:7])
            last = i
        print(f"  跌幅>{thr:.1%} | {lab}: 入场日占比 {m.mean():.0%}，其中击穿率 {hit.sum()/m.sum():.2%}，事件 {len(ev)} 次 {ev if len(ev) <= 8 else ''}")
