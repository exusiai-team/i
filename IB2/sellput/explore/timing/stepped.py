"""专题二 第二轮 #7：回测按实盘的逐步让价限价单（IWM.md 7.2"实盘限价"），对比回测固定 k = 0.5（只研究）。
同一组腿与张数：13:30 挂 k = 0（中间价）到 13:44 → 没成交在 13:45 按当时报价改 k = 0.5 挂到 13:54 → 再没成交在 13:55 改 k = 0.75 挂到 13:59 → 放弃。
权利金 ≥ 对手价 85% 的下限在 k ≤ 0.75 时总满足，不另查。两条流都这样下；其余与 IWMWG60 相同。
在 IB2/ 下运行：python -B sellput/explore/timing/stepped.py"""
import sys
from dataclasses import replace
from datetime import time
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.contract import Order  # noqa: E402
from scripts.engine.market import Need  # noqa: E402
from scripts.plugin import weekday  # noqa: E402
from scripts.plugin.weekday import entry_limit  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402
from full import seg  # noqa: E402

STEPS = ((time(13, 45), 0.5, time(13, 54)), (time(13, 55), 0.75, time(13, 59)))


class Stepped(IWMW):
    VARIANTS = {"STEP": replace(IWMW.VARIANTS["IWMWG60"], entry=(0.0, True))}

    def needs(self):
        return {"IWM": Need(14, (time(13, 30), time(13, 45), time(13, 55), weekday.EXPIRY_CHECK))}

    def times(self, day):
        return time(13, 30), time(13, 45), time(13, 55), weekday.EXPIRY_CHECK, spec.MARKET_CLOSE

    def on_time(self, bt):
        self._bt = bt
        t, now = bt.now.date(), bt.now.time()
        if self._day != t:
            self._start_day(bt)
        if now == weekday.EXPIRY_CHECK:
            self._expiry(bt, minute=True)
        if now == time(13, 30):
            weekday.LIMIT_TILL["IWM"] = time(13, 44)
            for s in self.streams:
                if s.weekday == t.weekday():
                    self._open(bt, s, now)                 # 没成交的进 self.chase（entry 的 chase = True）
        for at, k, till in STEPS:
            if now == at and self.chase:
                keep = []
                for s, sym, legs, qty, tag in self.chase:
                    bid, ask = bt.view.quotes([x.contract for x in legs], at)
                    lim = entry_limit(legs, bid, ask, k)
                    if lim is None:
                        continue
                    f = bt.submit(Order(legs, qty, "limit", lim, tag, confirm=self.tier.entry_confirm), good_till=till)
                    if f is not None:
                        self.meta[max(bt.book.positions)] = (s, sym)
                    else:
                        keep.append((s, sym, legs, qty, tag))
                self.chase = keep
        if now == time(13, 55, 0) and False:
            pass
        if now == spec.MARKET_CLOSE:
            self.chase = []
            self._expiry(bt, minute=False)
            self._exits(bt)


def main():
    st = Stepped("STEP")
    market = load_market([st])
    res = backtest(st, market, spec.CAPITAL, (spec.S0, spec.DATA_END))
    weekday.LIMIT_TILL["IWM"] = time(13, 59)
    ev = res.events.group_by("kind").len()
    for k, (a, b) in {"FULL": (spec.S0, spec.DATA_END), "IS": (spec.S0, spec.IS_END), "OOS": spec.OOS}.items():
        r = seg(res.equity, a, b)
        print(f"STEP {k}: {r['cagr']:.1%} / {r['mdd']:.1%} / Calmar {r['calmar']:.2f}")
    print("成交笔数", res.trades.height, ev.to_dicts())
    by = res.trades.with_columns(res.trades["opened"].dt.strftime("%H:%M").alias("hm")).group_by("hm").len().sort("hm")
    print("成交分钟分布（按 10 分钟）", by.with_columns(by["hm"].str.slice(0, 4)).group_by("hm").agg(by["len"].sum() if False else __import__("polars").col("len").sum()).sort("hm").to_dicts())
    hit = res.trades.filter(res.trades["opened"].dt.date().cast(str) == "2026-08-28")
    print("2026-08-28：", hit.select("tag", "opened", "pnl").to_dicts() or "没成交")


if __name__ == "__main__":
    main()
