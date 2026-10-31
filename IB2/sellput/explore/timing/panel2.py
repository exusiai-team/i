"""专题二·深入 第 1 步：扩样本的周五择时面板（经现行 IB2/scripts 引擎，口径 L 的成交；只研究）。

和 sweep.py 的区别（为了学"几点卖更值"，样本越大越好、噪声越少越好）：
  - 只开周五流；周二到期挂牌（2024-04-23）前用 IWM 自己的周五 → 周一（iwm_fri1_d25_w2，2021-10 起挂牌，真实报价）当替身；
  - 不设门槛（rv_gate 放到 99，VIX 等也不查），门槛另在评估时按 IWMWG60 的规则加回；
  - 市价单开仓（去掉限价成交与否的随机性）；
  - 每次开仓另记当时的链状态：平价远期 F、短腿 / 长腿行权价、短腿 IV、平价 put IV、Δ0.10 put IV（偏斜）、到期剩余年数 T、两腿半价差。
每笔收益率 ret = pnl / (每组最大亏损 × 张数)，与张数、净值路径无关。
窗口 2021-10-15 → DATA_END。输出 out/p2_<HHMM>.parquet（逐笔 + 链状态）。
在 IB2/ 下运行：python -B sellput/explore/timing/panel2.py [HHMM ...]"""
import math
import os
import sys
import time as _t
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import Need  # noqa: E402
from scripts.plugin import weekday  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
SLOTS = [f"{h:02d}{m:02d}" for h in range(10, 16) for m in range(0, 60, 10) if (h, m) <= (15, 30)]
START = date(2021, 10, 15)
FRI, ALT = "iwm_fri2_d25_w2", "iwm_fri1_d25_w2"
# P2_K=k：改成现行的限价单（限价 = 中间价 + k × 半个对手价差，挂到 LIMIT_TILL，没成交不补），给成交概率模型（PLAN #8）用；产出 p2k<k>_<HHMM>
K = os.environ.get("P2_K")
TIER = replace(IWMW.VARIANTS["IWMWG60"], weights={FRI: IWMW.VARIANTS["IWMWG60"].weights[FRI]}, alt={FRI: ALT},
               rv_gate=(60, 99.0), entry=None if K is None else (float(K), False))
TAG = "p2" if K is None else f"p2k{K}"
# P2_MON=1：改建周一流（iwm_mon1_d25_w2：周一 → 周二，周二到期挂牌后才有；门槛照现行 VIX ≤ 30），产出 p2mon_<HHMM>（第三轮 #1）
MON = os.environ.get("P2_MON") == "1"
if MON:
    MON1 = "iwm_mon1_d25_w2"
    TIER = replace(IWMW.VARIANTS["IWMWG60"], weights={MON1: IWMW.VARIANTS["IWMWG60"].weights[MON1]}, entry=None)
    TAG, START = "p2mon", date(2024, 4, 19)


def at(s: str) -> time:
    return time(int(s[:2]), int(s[2:]))


class Panel(IWMW):
    VARIANTS = {"P2": TIER}
    SLOT: time = time(13, 30)
    LOG: list = []

    def needs(self):
        return {"IWM": Need(14, (self.SLOT, weekday.EXPIRY_CHECK))}

    def times(self, day):
        return self.SLOT, weekday.EXPIRY_CHECK, spec.MARKET_CLOSE

    def on_time(self, bt):
        self._bt = bt
        t, now = bt.now.date(), bt.now.time()
        if self._day != t:
            self._start_day(bt)
        if now == weekday.EXPIRY_CHECK:
            self._expiry(bt, minute=True)
        if now == self.SLOT and t.weekday() == (0 if MON else 4):
            for s in self.streams:
                n0 = len(bt.book.trades) + len(bt.book.positions)
                self._open(bt, s, now)
                if len(bt.book.trades) + len(bt.book.positions) > n0:
                    self._log(bt, s)
        if now == spec.MARKET_CLOSE:
            self._expiry(bt, minute=False)
            self._exits(bt)

    def _log(self, bt, s):
        """刚开的那组：从同一时刻的 greeks 缓存取链状态（键与 _pick 相同，不会重算）。"""
        pid = max(bt.book.positions)
        p = bt.book.positions[pid]
        short = next(x for x in p.legs if x.ratio < 0).contract
        long_ = next(x for x in p.legs if x.ratio > 0).contract
        g = bt.view.cached(("weekday.greeks", "IWM", short.expiration, self._prev), lambda: None)
        K, b, a, dl, F = g
        mid = (b + a) / 2
        T = max((datetime.combine(short.expiration, spec.MARKET_CLOSE) - bt.now).total_seconds(), 60) / 86400 / 365
        df = math.exp(-self._rate(bt.view, self._prev) * T)
        from scripts.plugin.greeks import implied_vol
        ok = (b > 0) & (a > b)
        iv = np.full(len(K), np.nan)
        iv[ok] = implied_vol(mid[ok] / df, F, K[ok], T, False)

        def at_k(k):
            j = np.flatnonzero(K == k)
            return j[-1] if len(j) else None

        def near_delta(d):
            c = np.isfinite(dl) & np.isfinite(iv)
            return float(iv[c][np.argmin(np.abs(dl[c] + d))]) if c.any() else None
        js, jl = at_k(short.strike), at_k(long_.strike)
        c = np.isfinite(iv)
        self.LOG.append(dict(id=pid, d=bt.now.date(), F=float(F), Ks=short.strike, Kl=long_.strike, T=T,
                             iv_s=float(iv[js]) if js is not None else None,
                             iv_atm=float(iv[c][np.argmin(np.abs(K[c] - F))]) if c.any() else None,
                             iv_10=near_delta(0.10), iv_40=near_delta(0.40),
                             hs_s=float((a[js] - b[js]) / 2) if js is not None else None,
                             hs_l=float((a[jl] - b[jl]) / 2) if jl is not None else None,
                             stream=s.name))


def one(hhmm: str):
    Panel.SLOT, Panel.LOG = at(hhmm), []
    st = Panel("P2")
    market = load_market([st], window=(START, spec.DATA_END))
    res = backtest(st, market, spec.CAPITAL, (START, spec.DATA_END))
    tr = res.trades.with_columns(pl.col("opened").dt.date().alias("d"))
    if not Panel.LOG:
        return pl.DataFrame()
    x = pl.DataFrame(Panel.LOG).join(tr.select("id", "tag", "qty", "open_net", "risk", "pnl", "exit", "expiration"), on="id")
    x = x.with_columns(pl.lit(hhmm).alias("t"), (pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("ret"),
                       (-pl.col("open_net") / (pl.col("Ks") - pl.col("Kl"))).alias("cr"))
    weekday.LIMIT_TILL["IWM"] = time(13, 59)
    x.write_parquet(OUT / f"{TAG}_{hhmm}.parquet")
    return x


def main():
    for h in sys.argv[1:] or SLOTS:
        t0 = _t.perf_counter()
        x = one(h)
        print(f"{h}  n {x.height}  ret 均值 {x['ret'].mean():.4f}  中位 {x['ret'].median():.4f}  {_t.perf_counter() - t0:.0f}s", flush=True)
    print("done")


if __name__ == "__main__":
    main()
