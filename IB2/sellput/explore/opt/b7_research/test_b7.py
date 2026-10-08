import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "b2_gate_research"), str(HERE.parent), str(HERE)]
import gate_lib as gl  # noqa: E402
import inventory as inv  # noqa: E402
import protection as pr  # noqa: E402
import selection as sel  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402

OFF = gl.Offline()


class SelectionTest(unittest.TestCase):
    def test_v0_reproduces_cached_trades(self):
        b = sel.load_iwm_book(OFF, 0.5)
        cfg = S.backtest_spec(S.STREAMS["iwm_mon1"])["cfg"]
        ref = OFF.gen_trades_cached(cfg, 0.5)
        new = sel.gen_trades(b, cfg, sel.make_vertical("V0", lambda d: b.settle[d]))
        self.assertEqual([x.t0 for x in ref], [x.t0 for x in new])
        for a, c in zip(ref, new):
            self.assertTrue(np.array_equal(a.pnl, c.pnl))
            self.assertEqual([(l.strike, l.qty) for l in a.legs], [(l.strike, l.qty) for l in c.legs])

    def test_constrained_variants_never_widen_tail_or_move_toward_atm(self):
        b = sel.load_iwm_book(OFF, 0.5)
        cfg = S.backtest_spec(S.STREAMS["iwm_fri1"])["cfg"]
        ref = OFF.gen_trades_cached(cfg, 0.5)
        for v in ("V1", "V2", "V3"):
            new = sel.gen_trades(b, cfg, sel.make_vertical(v, lambda d: b.settle[d]))
            for a, c in zip(ref, new):
                self.assertLessEqual(c.legs[0].strike, a.legs[0].strike + 1e-9)


    def test_choice_ignores_future_quotes(self):
        """决策日之后的报价乘 3，V1 在决策日选出的腿必须不变。"""
        from bt import Book
        p = OFF.data.ENRICHED / "IWM_dte50.parquet"
        from bt import COLS
        q = pl.read_parquet(p, columns=COLS)
        settle = {r["date"]: float(r["close"]) for r in OFF.yf_daily("IWM").iter_rows(named=True)}
        b = Book(q, settle, fee=0.65, slip=0.5)
        cutoff = date(2025, 1, 1)
        fut = pl.col("date") > cutoff
        q2 = q.with_columns([pl.when(fut).then(pl.col(c) * 3).otherwise(pl.col(c)).alias(c) for c in ("bid", "ask", "mid")])
        b2 = Book(q2, settle, fee=0.65, slip=0.5)
        cfg = S.backtest_spec(S.STREAMS["iwm_fri1"])["cfg"]
        v1, v2 = sel.make_vertical("V1", lambda d: settle[d]), sel.make_vertical("V1", lambda d: settle[d])
        days = [d for d in b.dates if date(2024, 6, 1) <= d <= cutoff and d.weekday() == 4][:30]
        self.assertTrue(days)
        for d in days:
            E = b.expiry(d, 3, 3, 5)
            if E is None:
                continue
            a, c = v1(b, d, E, "P", 0.20, 0.08), v2(b2, d, E, "P", 0.20, 0.08)
            self.assertEqual([(l.strike, l.qty) for l in a], [(l.strike, l.qty) for l in c])


class ProtectionTest(unittest.TestCase):
    def test_overlay_without_trades_is_identity(self):
        dates = [date(2024, 1, i) for i in range(1, 6)]
        eq = np.array([100.0, 101, 102, 103, 104])
        out, per = pr.overlay(dates, eq, [], 100.0)
        self.assertTrue(np.array_equal(out, eq))
        self.assertEqual(per, [])

    def test_overlay_uses_integer_units_from_prior_equity(self):
        from bt import Trade
        dates = [date(2024, 1, i) for i in range(1, 6)]
        eq = np.array([1000.0, 1000, 1000, 1000, 1000])
        tr = Trade(dates[1], [], 100.0, 100.0, dates[1:3], np.array([-100.0, 50.0]))
        pr.BUDGET = 0.25                                  # 0.25 × 1000 / 100 = 2.5 → 2 张
        out, per = pr.overlay(dates, eq, [tr], 1000.0)
        pr.BUDGET = 0.01
        self.assertEqual(per[0][1], 2.0)
        self.assertEqual(float(out[-1]), 1000 + 2 * (-100 + 50))


def _put(t0, dates, pnl, cost0=100.0, exit="signal", slip=(0.0, 0.0)):
    from bt import Leg, Trade
    return Trade(t0, [Leg(dates[-1], "P", 90.0, 1)], cost0, cost0, list(dates), np.array(pnl, float), exit,
                 {"slip_open": slip[0], "slip_close": slip[1]})


class AccountingTest(unittest.TestCase):
    D = [date(2024, 1, d) for d in (2, 3, 4, 5, 8, 9, 10)]

    def sim(self, prot, cal=None, budget=0.1, capital=1000.0, **kw):
        import accounting as ac
        return ac.simulate([], cal or self.D, 0.1, capital, {}, {}, prot=prot, budget=budget, **kw)

    def test_missing_calendar_day_is_an_error_not_a_silent_drop(self):
        import accounting as ac
        tr = _put(self.D[1], self.D[1:4], [-10.0, 30.0, -5.0])
        cal = [d for d in self.D if d != self.D[2]]          # 基线日历缺了保护腿的一个损益日
        with self.assertRaises(ac.GapError):
            self.sim([tr], cal)
        old, _ = pr.overlay(cal, np.full(len(cal), 1000.0), [tr], 1000.0)
        new = self.sim([tr])
        self.assertNotEqual(float(old[-1]), float(new["eq"]["equity"][-1]))   # 旧口径漏记 +30
        self.assertAlmostEqual(float(new["eq"]["equity"][-1]), 1000.0 + 1 * (-10 + 30 - 5))

    def test_window_counts_only_in_window_marks(self):
        import accounting as ac
        tr = _put(self.D[0], self.D[:6], [-10.0, 5.0, 40.0, 20.0, -7.0, 3.0])   # 峰值前开、谷底后平
        r = self.sim([tr])
        w = ac.window(r["ledger"], self.D[1], self.D[3])
        self.assertAlmostEqual(w["prot_pnl"], 40.0 + 20.0)
        self.assertEqual(w["prot_buy"], 0.0)                 # 窗口前的买入支出不算窗口损益

    def test_buy_expense_is_not_a_loss_and_books_reconcile(self):
        import accounting as ac
        tr = _put(self.D[1], self.D[1:3], [-1.3, 12.0], cost0=100.0, slip=(2.0, 3.0))
        r = self.sim([tr])
        L = r["ledger"]
        self.assertAlmostEqual(float(L["prot_buy"][1]), 100.0)
        self.assertAlmostEqual(float(L["prot_pnl"][1]), -1.3)             # 当日损失只是 mid 差 + 佣金
        self.assertAlmostEqual(float(L["cash"][1]), 1000.0 - 100.0 - 0.65)
        self.assertAlmostEqual(float(L["prot_value"][1]), 100.0 + 0.65 - 1.3)
        self.assertAlmostEqual(float(L["prot_sell"][2]), 100.0 + 0.65 - 1.3 + 12.0 + 0.65)
        self.assertAlmostEqual(float(L["prot_fee"].sum()), 1.30)
        self.assertAlmostEqual(float(L["prot_slip"].sum()), 5.0)
        self.assertLess(ac.reconcile(r, 1000.0), 1e-9)
        self.assertLess(ac.trade_ledger_check(r, self.D), 1e-9)

    def test_open_at_end_is_marked_unrealized(self):
        tr = _put(self.D[4], self.D[4:] + [date(2024, 1, 11)], [-1.0, 2.0, 3.0, 50.0])
        r = self.sim([tr])
        self.assertAlmostEqual(float(r["eq"]["equity"][-1]), 1004.0)      # 11 日的 +50 在样本外，不计
        self.assertAlmostEqual(float(r["ledger"]["unrealized"][-1]), 4.0)
        self.assertEqual(len(r["open_end"]), 1)

    def test_room_limits_protection_in_exec_mode(self):
        tr = _put(self.D[1], self.D[1:3], [-1.0, 1.0], cost0=600.0)
        r = self.sim([tr], budget=1.0, max_util=0.5)           # 1000×0.5=500 < 600：一张都买不起
        self.assertEqual(r["prot_done"], [])
        self.assertEqual(r["prot_cut"], 1)

    def test_zero_protection_equals_portfolio_tail(self):
        import accounting as ac
        cal = ac.stock_calendar(OFF)
        sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
        spot = {s: {r["date"]: float(r["close"]) for r in OFF.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
        for tier in ("B4", "B4X"):
            OFF.tier = S.TIERS[tier]
            OFF._streams_cache.pop(0.5, None)
            trades = OFF.flatten(OFF.load_streams(0.5))
            a, done, ca = tail.portfolio_tail(trades, cal, 0.1, 25000, spot, sym, S.tail_scen(tier), S.TAIL_CAP[tier])
            b = ac.simulate(trades, cal, 0.1, 25000, spot, sym, S.tail_scen(tier), S.TAIL_CAP[tier])
            self.assertEqual(float((a["equity"] - b["eq"]["equity"]).abs().max()), 0.0)
            self.assertEqual(ca, b["cut"])
            ac.reconcile(b, 25000)
            self.assertLess(ac.trade_ledger_check(b, cal), 1e-6)
            f = ac.simulate(trades, cal, 0.1, 25000, spot, sym, frozen={id(tr): u for tr, u in done})
            self.assertEqual(float((a["equity"] - f["eq"]["equity"]).abs().max()), 0.0)
            old = OFF.calendar()                              # 688 日历上的基线在共有日期逐位相同
            o, _, _ = tail.portfolio_tail(trades, old, 0.1, 25000, spot, sym, S.tail_scen(tier), S.TAIL_CAP[tier])
            m = a.join(o, on="date", suffix="_o")
            self.assertEqual(float((m["equity"] - m["equity_o"]).abs().max()), 0.0)


class ExtensionHooksTest(unittest.TestCase):
    def test_p5_and_shallow_hooks_degenerate_to_baseline(self):
        """预算 0 的 P5、宽松到不起作用的浅跌上限：都必须与 portfolio_tail 逐位一致。"""
        import accounting as ac
        from allocation import SHALLOW, portfolio_j1
        cal = ac.stock_calendar(OFF)
        sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
        spot = {s: {r["date"]: float(r["close"]) for r in OFF.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
        OFF.tier = S.TIERS["B4X"]
        OFF._streams_cache.pop(0.5, None)
        trades = OFF.flatten(OFF.load_streams(0.5))
        args = (trades, cal, 0.1, 25000, spot, sym, S.tail_scen("B4X"), S.TAIL_CAP["B4X"])
        a, _, ca = tail.portfolio_tail(*args)
        for kw in ({"prot_in_book": True}, {"extra_scen": SHALLOW, "extra_caps": (1e9,) * 3}):
            b = ac.simulate(*args, **kw)
            self.assertEqual(float((a["equity"] - b["eq"]["equity"]).abs().max()), 0.0)
        c, _, cc, _ = portfolio_j1(*args, mode="screen", extra_scen=SHALLOW, extra_caps=(1e9,) * 3)
        self.assertEqual(float((a["equity"] - c["equity"]).abs().max()), 0.0)
        self.assertEqual(ca, cc)

    def test_protection_in_book_releases_budget(self):
        """同一天：先买的保护腿计入情景账本后，被尾部上限削减的短仓张数不减反增。"""
        import accounting as ac
        from bt import Leg, Trade
        d = [date(2024, 1, 2), date(2024, 1, 3)]
        short = Trade(d[0], [Leg(d[1], "P", 100.0, -1), Leg(d[1], "P", 90.0, 1)], -100.0, 900.0, d, np.array([0.0, 100.0]),
                      "expiry", {"stream": "s", "w": 1.0})
        put = Trade(d[0], [Leg(date(2024, 2, 1), "P", 95.0, 1)], 50.0, 50.0, d, np.array([0.0, 0.0]), "signal", {})
        spot = {"IWM": {d[0]: 100.0, d[1]: 100.0}, "SPY": {d[0]: 100.0, d[1]: 100.0}}
        kw = dict(scen=((0.10, 0.0),), caps=(0.02,), prot=[put], budget=0.005)
        base = ac.simulate([short], d, 1.0, 100000, spot, {"s": "IWM"}, **kw)
        rel = ac.simulate([short], d, 1.0, 100000, spot, {"s": "IWM"}, prot_in_book=True, **kw)
        self.assertGreater(rel["done"][0][1], base["done"][0][1])


class AllocationTest(unittest.TestCase):
    def test_milp_matches_bruteforce_and_lp_bounds_it(self):
        import itertools
        import allocation as al
        vals, risks = [3.0, 5.0, 4.0], [10.0, 20.0, 15.0]
        pays = [[-7.0, 0.0], [-12.0, -3.0], [-9.0, -5.0]]      # 3 笔 × 2 情景
        book, caps, eq, room, tg = [-5.0, 0.0], [0.5, 0.2], 100.0, 60.0, [3, 2, 3]
        x, obj, lpb = al.solve(vals, risks, pays, book, caps, eq, room, tg)
        best = max((sum(v * u for v, u in zip(vals, us)), us) for us in itertools.product(*(range(t + 1) for t in tg))
                   if all(book[s] + sum(u * p[s] for u, p in zip(us, pays)) >= -caps[s] * eq - 1e-9 for s in range(2))
                   and sum(u * r for u, r in zip(us, risks)) <= room + 1e-9)
        self.assertAlmostEqual(obj, best[0])
        self.assertGreaterEqual(lpb + 1e-9, obj)
        for s in range(2):
            self.assertGreaterEqual(book[s] + sum(u * p[s] for u, p in zip(x, pays)), -caps[s] * eq - 1e-9)

    def test_estimator_ignores_immature_and_future_trades(self):
        import allocation as al
        from bt import Trade
        d = [date(2024, 1, i) for i in range(1, 11)]
        mk = lambda t0, last, tot: Trade(t0, [], -1.0, 10.0, [t0, last], np.array([0.0, tot]), "expiry", {"stream": "a"})
        a = [mk(d[0], d[2], 5.0), mk(d[1], d[6], 7.0)]
        b = [mk(d[0], d[2], 5.0), mk(d[1], d[6], 700.0), mk(d[5], d[9], -900.0)]   # 未来/未成熟标签被改
        self.assertEqual(al.Estimator(a).at(d[4]), al.Estimator(b).at(d[4]))


class InventoryTest(unittest.TestCase):
    def test_registered_spy_paths_match_cache(self):
        prov = inv.provider(OFF, ("spy_thu6",))
        cfg = S.backtest_spec(S.STREAMS["spy_thu6"])["cfg"]
        ref = gl.Offline.gen_trades_cached(OFF, cfg, 0.5)
        new = prov(cfg, 0.5)
        self.assertEqual(len(ref), len(new))
        for a, c in zip(ref, new):
            self.assertTrue(np.array_equal(a.pnl, c.pnl) and a.dates == c.dates)

    def test_no_policy_equals_portfolio_tail(self):
        cal = OFF.calendar()
        sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
        spot = {s: {r["date"]: float(r["close"]) for r in OFF.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
        OFF.tier = S.TIERS["B4"]
        OFF._streams_cache.pop(0.5, None)
        trades = OFF.flatten(OFF.load_streams(0.5))
        a, _, ca = tail.portfolio_tail(trades, cal, 0.1, 25000, spot, sym, S.tail_scen("B4"), S.TAIL_CAP["B4"])
        b, _, cb, ex = inv.portfolio_exit(trades, cal, 0.1, 25000, spot, sym, S.tail_scen("B4"), S.TAIL_CAP["B4"])
        self.assertEqual(float((a["equity"] - b["equity"]).abs().max()), 0.0)
        self.assertEqual((ca, ex), (cb, 0))
        c, _, cc, _ = inv.portfolio_exit(trades, cal, 0.1, 25000, spot, sym, S.tail_scen("B4"), S.TAIL_CAP["B4"],
                                         order=lambda ts: list(ts))
        self.assertEqual(float((a["equity"] - c["equity"]).abs().max()), 0.0)


if __name__ == "__main__":
    unittest.main()
