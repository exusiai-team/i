"""账户：现金、持仓、盯市、在场上限、到期现金交割、成交明细。"""
import unittest
from datetime import date, datetime

from scripts import spec
from scripts.engine.account import Book
from scripts.engine.contract import Leg, OptionContract, Order
from scripts.engine.fill import Fill

E = date(2026, 10, 16)
S = OptionContract("IWM", E, 200.0, "P")
L = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(S, -1), Leg(L, +1))
CLOSE = (Leg(S, +1), Leg(L, -1))
T0 = datetime(2026, 10, 13, 13, 30)
FEE2 = spec.FEE_PER_CONTRACT * 2


def opened(book, qty=2, net=-1.05, tag="s"):
    o = Order(SPREAD, qty, tag=tag)
    return book.open(Fill(o, T0, net, FEE2 * qty, False))


class Open(unittest.TestCase):
    def test_cash_and_inplay(self):
        b = Book(25_000)
        p = opened(b)
        self.assertAlmostEqual(b.cash, 25_000 + 105 * 2 - FEE2 * 2)
        self.assertAlmostEqual(b.inplay(), (400 - 105) * 2)
        self.assertEqual((p.qty, p.tag), (2, "s"))

    def test_room_check(self):
        b = Book(1_000)
        self.assertTrue(b.room_for(SPREAD, 3, -1.05))       # 3 × 295 = 885 ≤ 1000
        self.assertFalse(b.room_for(SPREAD, 4, -1.05))      # 1180 > 1000

    def test_open_rejects_over_cap(self):
        b = Book(1_000)
        with self.assertRaises(ValueError):
            opened(b, qty=4)


class MarkAndEquity(unittest.TestCase):
    def test_mark_to_mid(self):
        b = Book(25_000)
        opened(b)
        b.mark({S: 1.00, L: 0.30})                         # 组合市值 = (−1.00 + 0.30) × 100 × 2
        self.assertAlmostEqual(b.equity(), b.cash - 140.0)

    def test_missing_mark_keeps_last(self):
        b = Book(25_000)
        opened(b)
        b.mark({S: 1.00, L: 0.30})
        b.mark({S: 0.80})                                  # 长腿缺报价：整组沿用上次市值
        self.assertAlmostEqual(b.equity(), b.cash - 140.0)

    def test_unmarked_position_valued_at_open(self):
        b = Book(25_000)
        opened(b)
        self.assertAlmostEqual(b.equity(), b.cash - 105 * 2)


class Close(unittest.TestCase):
    def test_full_close_records_trade(self):
        b = Book(25_000)
        p = opened(b)
        f = Fill(Order(CLOSE, 2), datetime(2026, 10, 14, 16, 0), 0.30, FEE2 * 2, False)
        b.close(p.id, f, kind="stop")
        self.assertEqual(b.positions, {})
        t = b.trades[-1]
        self.assertAlmostEqual(t["pnl"], (1.05 - 0.30) * 100 * 2 - FEE2 * 4)
        self.assertEqual((t["exit"], t["qty"], t["tag"]), ("stop", 2, "s"))
        self.assertAlmostEqual(b.cash, 25_000 + t["pnl"])

    def test_partial_close(self):
        b = Book(25_000)
        p = opened(b, qty=3)
        b.close(p.id, Fill(Order(CLOSE, 1), T0, 0.50, FEE2, False))
        self.assertEqual(b.positions[p.id].qty, 2)
        self.assertAlmostEqual(b.inplay(), 295 * 2)

    def test_close_must_reverse_legs(self):
        b = Book(25_000)
        p = opened(b)
        with self.assertRaises(ValueError):
            b.close(p.id, Fill(Order(SPREAD, 2), T0, -1.0, FEE2 * 2, False))


class LegClose(unittest.TestCase):
    def test_buy_back_short_only_then_long_expires(self):
        b = Book(25_000)
        p = opened(b)
        f = Fill(Order((Leg(S, +1),), 2), datetime(2026, 10, 16, 15, 50), 0.60, spec.FEE_PER_CONTRACT * 2, False)
        b.close(p.id, f, kind="buyback")
        q = b.positions[p.id]
        self.assertEqual([x.contract for x in q.legs], [L])
        self.assertEqual(q.risk, 0.0)                                       # 只剩买入的保护腿，不再占风险
        b.settle(E, {"IWM": 198.0})                                         # 196P 价外作废
        t = b.trades[-1]
        self.assertEqual(t["exit"], "buyback+expiry")
        self.assertAlmostEqual(t["pnl"], (1.05 - 0.60) * 100 * 2 - FEE2 * 2 - spec.FEE_PER_CONTRACT * 2)
        self.assertAlmostEqual(b.cash, 25_000 + t["pnl"])

    def test_leg_close_needs_full_qty(self):
        b = Book(25_000)
        p = opened(b, qty=2)
        with self.assertRaises(ValueError):
            b.close(p.id, Fill(Order((Leg(S, +1),), 1), T0, 0.6, 0.65, False))


class Expiry(unittest.TestCase):
    def test_cash_settles_at_intrinsic_no_fee(self):
        b = Book(25_000)
        p = opened(b)
        cash0 = b.cash
        b.settle(E, {"IWM": 198.0})                         # 卖出的 200P 亏 2，买入的 196P 作废
        self.assertAlmostEqual(b.cash, cash0 - 200 * 2)
        t = b.trades[-1]
        self.assertEqual(t["exit"], "expiry")
        self.assertAlmostEqual(t["pnl"], 105 * 2 - FEE2 * 2 - 400)

    def test_settle_only_expiring(self):
        b = Book(25_000)
        opened(b)
        b.settle(date(2026, 10, 15), {"IWM": 150.0})
        self.assertEqual(len(b.positions), 1)

    def test_settle_needs_spot(self):
        b = Book(25_000)
        opened(b)
        with self.assertRaises(KeyError):
            b.settle(E, {})


if __name__ == "__main__":
    unittest.main()
