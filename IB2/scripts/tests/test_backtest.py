"""回测循环：按策略声明的时刻回调、下单成交、收盘到期交割与盯市、净值与事件记录。"""
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

import polars as pl

from scripts import spec
from scripts.engine.backtest import backtest
from scripts.engine.contract import Leg, OptionContract, Order
from scripts.engine.market import FutureDataError, Market, Need
from scripts.engine.result import Result
from scripts.plugin.base import Strategy

D1, D2, D3, E = date(2026, 10, 12), date(2026, 10, 13), date(2026, 10, 14), date(2026, 10, 15)
S = OptionContract("IWM", E, 200.0, "P")
L = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(S, -1), Leg(L, +1))
ENTRY = time(13, 30)


def market(minute_days=(D2,)):
    days = [D1, D2, D3, E]
    daily = {t: pl.DataFrame({"date": days, "open": [1.0] * 4, "high": [1.0] * 4, "low": [1.0] * 4,
                              "close": [201.0, 200.5, 199.0, 198.0]}) for t in ("IWM", "^GSPC")}
    rows = [(d, E, k, "P", b, a) for d in days for k, b, a in ((200.0, 1.2, 1.3), (196.0, 0.3, 0.35))]
    eod = {"IWM": pl.DataFrame(rows, schema=["date", "expiration", "strike", "right", "bid", "ask"], orient="row")}
    mrows = [(d, ENTRY, E, k, "P", b, a) for d in minute_days for k, b, a in ((200.0, 1.5, 1.6), (196.0, 0.4, 0.45))]
    minute = {"IWM": pl.DataFrame(mrows, schema={"date": pl.Date, "minute": pl.Time, "expiration": pl.Date, "strike": pl.Float64,
                                                  "right": pl.String, "bid": pl.Float64, "ask": pl.Float64}, orient="row")}
    return Market.from_frames(daily, eod, minute)


class SellOnce(Strategy):
    name = "sell_once"

    def __init__(self, qty=2, fallback_eod=False, peek=False):
        self.qty, self.fallback_eod, self.peek, self.fills = qty, fallback_eod, peek, []

    def needs(self):
        return {"IWM": Need(eod_max_dte=7, minutes=(ENTRY,))}

    def times(self, day):
        return (ENTRY,) if day == D2 else ()

    def on_time(self, bt):
        if self.peek:
            bt.view.eod_chain("IWM")
        self.fills.append(bt.submit(Order(SPREAD, self.qty, tag="t")))


class Loop(unittest.TestCase):
    def test_sell_hold_to_expiry(self):
        st = SellOnce()
        r = backtest(st, market(), capital=25_000, window=(D1, E))
        f = st.fills[0]
        self.assertAlmostEqual(f.net, -1.05)
        self.assertEqual(f.at, datetime(2026, 10, 13, 13, 30))
        self.assertEqual(r.trades.height, 1)
        t = r.trades.row(0, named=True)
        self.assertEqual(t["exit"], "expiry")
        self.assertAlmostEqual(t["pnl"], 105 * 2 - 0.65 * 4 - 200 * 2)      # 到期 198：卖出的 200P 亏 2
        self.assertEqual(r.equity["date"].to_list(), [D1, D2, D3, E])
        self.assertAlmostEqual(r.equity["equity"][-1], 25_000 + t["pnl"])
        # D2 收盘按 EOD 中间价盯市：(−1.25 + 0.325) × 100 × 2
        self.assertAlmostEqual(r.equity["equity"][1], 25_000 + 105 * 2 - 0.65 * 4 - 92.5 * 2)

    def test_no_minute_quote_rejects_without_fallback(self):
        st = SellOnce()
        r = backtest(st, market(minute_days=()), capital=25_000, window=(D1, E))
        self.assertIsNone(st.fills[0])
        self.assertEqual(r.trades.height, 0)
        self.assertEqual(r.events.filter(pl.col("kind") == "no_quote").height, 1)

    def test_declared_fallback_uses_eod_and_flags(self):
        st = SellOnce(fallback_eod=True)
        r = backtest(st, market(minute_days=()), capital=25_000, window=(D1, E))
        self.assertAlmostEqual(st.fills[0].net, -(1.2 - 0.35))
        self.assertTrue(st.fills[0].fallback)
        self.assertTrue(r.trades["fallback"][0])

    def test_room_rejection_is_event(self):
        st = SellOnce(qty=100)
        r = backtest(st, market(), capital=25_000, window=(D1, E))
        self.assertIsNone(st.fills[0])
        self.assertEqual(r.events.filter(pl.col("kind") == "reject_room").height, 1)

    def test_strategy_cannot_peek(self):
        with self.assertRaises(FutureDataError):
            backtest(SellOnce(peek=True), market(), capital=25_000, window=(D1, E))

    def test_window_by_name(self):
        r = backtest(SellOnce(), market(), capital=25_000, window=(D2, D3))
        self.assertEqual(r.equity["date"].to_list(), [D2, D3])
        self.assertEqual(r.meta["window"], [str(D2), str(D3)])

    def test_close_api(self):
        class OpenThenClose(SellOnce):
            def times(self, day):
                return (ENTRY,) if day == D2 else (spec.MARKET_CLOSE,) if day == D3 else ()

            def on_time(self, bt):
                if bt.now.date() == D2:
                    super().on_time(bt)
                else:
                    for pid in list(bt.book.positions):
                        self.fills.append(bt.close(pid, kind="stop"))

        st = OpenThenClose()
        r = backtest(st, market(), capital=25_000, window=(D1, E))
        t = r.trades.row(0, named=True)
        self.assertEqual(t["exit"], "stop")
        self.assertAlmostEqual(t["close_net"], 1.3 - 0.3)                     # 买回 200P 按 ask、卖出 196P 按 bid
        self.assertAlmostEqual(t["pnl"], (1.05 - 1.0) * 100 * 2 - 0.65 * 8)


class Until(unittest.TestCase):
    def test_prefix_equals_shorter_run(self):
        full = backtest(SellOnce(), market(), capital=25_000, window=(D1, E))
        short = backtest(SellOnce(), market(), capital=25_000, window=(D1, D3))
        cut = full.until(D3)
        self.assertEqual(full.trades.height, 1)
        for f in ("equity", "trades", "events"):
            self.assertTrue(getattr(cut, f).equals(getattr(short, f)), f)
        self.assertEqual(cut.meta, short.meta)


class StopClose(unittest.TestCase):
    """条件平仓单（#41 记录 63）：从下单时刻起逐分钟看路径，触发那一分钟按对手价成交，成交时刻记实际分钟；没触发不成交、不退回 EOD、不记事件。"""
    MINS = (time(10, 0), time(10, 1), time(10, 2))

    def market(self):
        m = market()
        # 到期日 E 的三分钟：短腿 200P 涨上去（0.8 → 1.6 → 2.4），长腿 196P 0.10 / 0.12
        rows = [(E, t, E, k, "P", b, a) for t, sb, sa in zip(self.MINS, (0.7, 1.5, 2.3), (0.8, 1.6, 2.4))
                for k, b, a in ((200.0, sb, sa), (196.0, 0.10, 0.12))]
        extra = pl.DataFrame(rows, schema=m._mfull["IWM"].schema, orient="row")
        full = pl.concat([m._mfull["IWM"], extra])
        return Market.from_frames({t: m._daily[t] for t in m._daily}, {"IWM": m._eod["IWM"].df.with_columns(
            date=pl.Series([D1, D2, D3, E]).repeat_by(2).explode())}, {"IWM": full})

    def run_with(self, limit, fallback=False):
        class StopOnExpiry(SellOnce):
            def times(self, day):
                return (ENTRY,) if day == D2 else (time(10, 0),) if day == E else ()

            def on_time(self, bt):
                if bt.now.date() == D2:
                    super().on_time(bt)
                else:
                    for pid in list(bt.book.positions):
                        self.fills.append(bt.close(pid, kind="xstop", order_kind="stop", limit=limit,
                                                   good_till=time(10, 2), trigger="nat"))

        st = StopOnExpiry(fallback_eod=fallback)
        return st, backtest(st, self.market(), capital=25_000, window=(D1, E))

    def test_fills_at_trigger_minute(self):
        st, r = self.run_with(1.40)
        t = r.trades.row(0, named=True)
        self.assertEqual(t["exit"], "xstop")
        self.assertEqual(t["closed"], datetime.combine(E, time(10, 1)))      # 1.6 − 0.10 = 1.50 ≥ 1.40
        self.assertAlmostEqual(t["close_net"], 1.50)
        self.assertEqual(r.events.height, 0)

    def test_untriggered_does_nothing_even_with_fallback(self):
        st, r = self.run_with(5.0, fallback=True)
        self.assertIsNone(st.fills[-1])
        self.assertEqual(r.trades.row(0, named=True)["exit"], "expiry")
        self.assertEqual(r.events.height, 0)


class Persist(unittest.TestCase):
    def test_roundtrip(self):
        r = backtest(SellOnce(), market(), capital=25_000, window=(D1, E))
        with tempfile.TemporaryDirectory() as d:
            r.save(Path(d) / "x")
            r2 = Result.load(Path(d) / "x")
        self.assertTrue(r2.equity.equals(r.equity))
        self.assertTrue(r2.trades.equals(r.trades))
        self.assertEqual(r2.meta, r.meta)


if __name__ == "__main__":
    unittest.main()
