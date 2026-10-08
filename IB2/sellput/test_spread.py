"""离线单测：合成期权链，逐笔与账户手算对账。运行：python -m unittest IB2/sellput/test_spread.py"""
import sys
import unittest
from datetime import date

import numpy as np
import polars as pl

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import spread as SP  # noqa: E402
from test_sellput import daily  # noqa: E402


class Pricing(unittest.TestCase):
    def test_iv_round_trip_and_below_intrinsic(self):
        p = SP.bs_put(100.0, 90.0, 0.1, 0.8)
        self.assertAlmostEqual(float(SP.implied_vol_put(p, 100.0, 90.0, 0.1)), 0.8, places=6)
        self.assertTrue(np.isnan(SP.implied_vol_put(9.0, 100.0, 110.0, 0.1)))     # 低于内在价值 10
        self.assertTrue(np.isnan(SP.implied_vol_put(1.0, 100.0, 90.0, 0.0)))      # 到期日当天

    def test_put_delta_sign_and_moneyness(self):
        d = SP.put_delta(np.array([100.0, 100.0]), np.array([80.0, 100.0]), 0.1, 0.8)
        self.assertTrue(-0.5 < d[1] < -0.4 and -0.2 < d[0] < 0)


T0, E = date(2026, 3, 30), date(2026, 4, 3)       # 周一开仓，周五到期（dte = 4）
SPEC = SP.Spec(dte=(1, 4, 7), delta=None, otm=0.2, width=0.05, min_vol=0, max_rel_spread=1.0, slip=0.5, tp=0.8,
               sl=None, fee=0.65, risk=0.05, max_risk=0.5)


def puts(later=()):
    """3/30 开仓链（S=100）：75 (0.40/0.50)、80 (1.20/1.30)、85 (3.0/3.2)；later = [(date, (bid,ask)@80, (bid,ask)@75)]。"""
    rows = [(T0, E, 75.0, 0.40, 0.50, 10), (T0, E, 80.0, 1.20, 1.30, 10), (T0, E, 85.0, 3.0, 3.2, 10)]
    for d, s80, l75 in later:
        rows += [(d, E, 80.0, *s80, 10), (d, E, 75.0, *l75, 10)]
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("expiration", pl.Date), ("strike", pl.Float64),
                                                    ("bid", pl.Float64), ("ask", pl.Float64), ("volume", pl.Int64)])


def run(closes, later=(), sp=SPEC):
    d = daily(closes)
    tr, paths = SP.make_trades(SP.Chains(SP.enrich(puts(later), d)), d, sp, T0, T0)
    return d, tr, paths


class Trades(unittest.TestCase):
    """credit = mid 0.80 − 0.5 × 半个对手价宽 0.10 = 0.75；每张最大亏损 = (5 − 0.75) × 100 + 4 × 0.65 = 427.6"""

    def one(self, closes, later=(), sp=SPEC):
        return SP.filled(run(closes, later, sp)[1]).row(0, named=True)

    def test_take_profit_by_hand(self):
        # 3/31 平仓成本 0.40 + 0.05 = 0.45 > 0.15；4/1 = 0.025 + 0.5 × 0.075 = 0.0625 ≤ 0.2 × 0.75
        r = self.one([100] * 5, [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3)), (date(2026, 4, 1), (0.1, 0.2), (0.1, 0.15))])
        self.assertEqual((r["K_short"], r["K_long"], r["exit"], r["exit_date"], r["hold"]),
                         (80.0, 75.0, "tp", date(2026, 4, 1), 2))
        self.assertAlmostEqual(r["credit"], 0.75)
        self.assertAlmostEqual(r["exit_cost"], 0.0625)
        self.assertAlmostEqual(r["pnl"], (0.75 - 0.0625) * 100 - 4 * 0.65)
        self.assertAlmostEqual(r["max_loss"], 427.6)

    def test_expiry_otm_pays_no_close_fee(self):
        r = self.one([100, 100, 100, 100, 95])
        self.assertEqual(r["exit"], "expiry_otm")
        self.assertAlmostEqual(r["pnl"], 75 - 2 * 0.65)

    def test_expiry_between_strikes_closes_short_leg_only(self):
        r = self.one([100, 100, 100, 100, 78])
        self.assertEqual(r["exit"], "expiry_itm")
        self.assertAlmostEqual(r["pnl"], (0.75 - 2) * 100 - 3 * 0.65)

    def test_expiry_below_both_loses_max(self):
        r = self.one([100, 90, 80, 75, 70])
        self.assertAlmostEqual(r["pnl"], -427.6)
        self.assertAlmostEqual(r["ror"], -1.0)

    def test_stop_loss_multiple_of_credit(self):
        # 3/31 成本 1.25 + 0.075 = 1.325（亏 0.575 < 0.75）；4/1 成本 2.05 + 0.075 = 2.125（亏 1.375 ≥ 0.75）
        later = [(date(2026, 3, 31), (2.0, 2.2), (0.8, 0.9)), (date(2026, 4, 1), (3.0, 3.2), (1.0, 1.1))]
        r = self.one([100, 90, 85, 85, 85], later, SP.Spec(**{**SPEC.__dict__, "sl": 1.0}))
        self.assertEqual((r["exit"], r["exit_date"]), ("sl", date(2026, 4, 1)))
        self.assertAlmostEqual(r["pnl"], (0.75 - 2.125) * 100 - 4 * 0.65)

    def test_underlying_stop(self):
        later = [(date(2026, 3, 31), (2.0, 2.2), (0.8, 0.9))]
        r = self.one([100, 81, 85, 85, 85], later, SP.Spec(**{**SPEC.__dict__, "stop_buf": 0.02}))   # 81 ≤ 80 × 1.02
        self.assertEqual((r["exit"], r["exit_date"]), ("stop", date(2026, 3, 31)))

    def test_no_liquid_short_is_a_skip_row(self):
        _, tr, _ = run([100] * 5, sp=SP.Spec(**{**SPEC.__dict__, "min_vol": 11}))
        self.assertEqual(tr["exit"].to_list(), ["skip:no_liquid_short"])


class PickByDelta(unittest.TestCase):
    def test_delta_targets_and_liquidity(self):
        g = pl.DataFrame({"date": [T0] * 5, "expiration": [E] * 5, "strike": [70.0, 75, 80, 85, 90],
                          "bid": [0.1, 0.3, 0.8, 1.5, 2.5], "ask": [0.2, 0.4, 0.9, 1.6, 2.7], "volume": [5, 100, 100, 3, 100],
                          "delta": [-0.05, -0.12, -0.19, -0.22, -0.30], "iv": [1.0] * 5})
        g = g.with_columns(((pl.col("bid") + pl.col("ask")) / 2).alias("mid")).with_columns(
            ((pl.col("ask") - pl.col("bid")) / pl.col("mid")).alias("rel_spread"))
        ch = SP.Chains(g)
        sp = SP.Spec(dte=(1, 4, 7), delta=0.21, delta_tol=0.05, long_delta=0.10, min_vol=50, max_rel_spread=0.5)
        E_, i, j, c = SP._pick(ch, T0, 100.0, sp)
        self.assertEqual((E_, c["strike"][i], c["strike"][j]), (E, 80.0, 75.0))   # 85 最近但成交量 3 不达标
        sp = SP.Spec(**{**sp.__dict__, "long_delta": 0.08})
        self.assertEqual(SP._pick(ch, T0, 100.0, sp)[2], 0)                       # 0.05 比 0.12 更接近 0.08 → 70


class Account(unittest.TestCase):
    def test_sizing_equity_and_tp_by_hand(self):
        later = [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3)), (date(2026, 4, 1), (0.1, 0.2), (0.1, 0.15))]
        d, tr, paths = run([100] * 5, later)
        eq, acct = SP.simulate(tr, paths, d, SPEC, T0, E)
        n = int(25_000 * 0.05 // 427.6)                                # = 2
        self.assertEqual(acct["n"].to_list(), [n])
        e = eq["equity"].to_list()
        self.assertAlmostEqual(e[0], 25_000 - 0.05 * 100 * n - 2 * 0.65 * n)            # 开仓当天：滑点 + 佣金
        self.assertAlmostEqual(e[1], 25_000 + (0.75 - 0.40) * 100 * n - 2 * 0.65 * n)   # 3/31 按中间价 0.40 盯市
        self.assertAlmostEqual(e[2], 25_000 + ((0.75 - 0.0625) * 100 - 4 * 0.65) * n)   # 4/1 止盈落袋
        self.assertAlmostEqual(e[-1], e[2])

    def test_max_risk_caps_second_entry(self):
        later = [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3))]
        d = daily([100] * 5)
        sp = SP.Spec(**{**SPEC.__dict__, "max_risk": 0.06})
        tr, paths = SP.make_trades(SP.Chains(SP.enrich(puts(later), d)), d, sp, T0, date(2026, 3, 31))
        eq, acct = SP.simulate(tr, paths, d, sp, T0, E)
        # 第二笔 3/31：credit 0.40 − 0.05 = 0.35，每张最大亏损 467.6；预算 0.06 × 25067.4 − 2 × 427.6 = 648.8 → 1 张
        self.assertEqual(acct.sort("t")["n"].to_list(), [2, 1])
        self.assertAlmostEqual(eq["at_risk"][1], 2 * 427.6 + 467.6)


class CSP(unittest.TestCase):
    """同一短腿 80 单卖：credit = mid 1.25 − 0.5 × 半个价差 0.05 = 1.225；一条腿佣金；最大亏损 = (80 − 1.225) × 100 + 2 × 0.65 = 7878.8"""

    def one(self, closes, later=()):
        d = daily(closes)
        ch = SP.csp_chains(SP.Chains(SP.enrich(puts(later), d)))
        tr, _ = SP.make_trades(ch, d, SP.as_csp(SPEC), T0, T0)
        return SP.filled(SP.csp_fees(tr, SPEC.fee)).row(0, named=True)

    def test_expiry_otm_one_leg_fees(self):
        r = self.one([100, 100, 100, 100, 95])
        self.assertEqual((r["K_short"], r["K_long"], r["exit"]), (80.0, 0.0, "expiry_otm"))
        self.assertAlmostEqual(r["credit"], 1.225)
        self.assertAlmostEqual(r["pnl"], 122.5 - 0.65)
        self.assertAlmostEqual(r["max_loss"], 7878.8)

    def test_expiry_itm_loses_intrinsic(self):
        r = self.one([100, 90, 80, 75, 70])
        self.assertEqual(r["exit"], "expiry_itm")
        self.assertAlmostEqual(r["pnl"], (1.225 - 10) * 100 - 2 * 0.65)

    def test_take_profit_and_notional_sizing(self):
        # 4/1 平仓成本 0.15 + 0.5 × 0.05 = 0.175 ≤ 0.2 × 1.225；名义 100% → 单笔预算 25% × 100k = 25,000 → 3 张
        later = [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3)), (date(2026, 4, 1), (0.1, 0.2), (0.1, 0.15))]
        d = daily([100] * 5)
        ch = SP.csp_chains(SP.Chains(SP.enrich(puts(later), d)))
        feats = pl.DataFrame({"date": [T0], "vrp": [0.4]})
        _, eq, acct = SP.backtest_csp(ch, d, feats, SPEC, notional=1.0, vrp_min=0.3, period=(T0, E), capital=100_000)
        r = acct.row(0, named=True)
        self.assertEqual((r["exit"], r["exit_date"], r["n"]), ("tp", date(2026, 4, 1), 3))
        self.assertAlmostEqual(r["pnl"], (1.225 - 0.175) * 100 - 2 * 0.65)
        self.assertAlmostEqual(eq["equity"][-1], 100_000 + 3 * r["pnl"])


class Metrics(unittest.TestCase):
    def test_drawdown_and_return(self):
        eq = pl.DataFrame({"date": [date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 6)],
                           "equity": [26_000.0, 23_400.0, 27_000.0], "at_risk": [0.0] * 3})
        m = SP.metrics(eq, pl.DataFrame(), 25_000)
        self.assertAlmostEqual(m["max_dd"], -0.1)
        self.assertAlmostEqual(m["total_return"], 0.08)
        self.assertEqual((m["dd_peak"], m["dd_trough"], m["longest_dd_days"]), (date(2026, 1, 2), date(2026, 1, 5), 1))

    def test_buy_hold_and_monthly_returns(self):
        d = daily([100, 110, 99, 120, 132])                 # 3/30、3/31 | 4/1 – 4/3
        eq = SP.buy_hold(d, T0, E)
        np.testing.assert_allclose(eq["equity"].to_numpy(), [25_000 * x for x in (1.0, 1.1, 0.99, 1.2, 1.32)])
        m = SP.monthly_returns(eq)["m_ret"].to_list()
        self.assertAlmostEqual(m[0], 0.10)                  # 3 月末 27,500 / 起始 25,000
        self.assertAlmostEqual(m[1], 0.20)                  # 4 月末 33,000 / 27,500
        self.assertAlmostEqual(SP.metrics(eq, pl.DataFrame())["max_dd"], -0.10)
        self.assertAlmostEqual(float(SP.drawdown(eq).min()), -0.10)


class Report(unittest.TestCase):
    LATER = [(date(2026, 3, 31), (0.6, 0.7), (0.2, 0.3)), (date(2026, 4, 1), (0.1, 0.2), (0.1, 0.15))]

    def test_vrp_filter_blocks_or_allows_entry(self):
        d = daily([100] * 5)
        ch, feats = SP.Chains(SP.enrich(puts(self.LATER), d)), pl.DataFrame({"date": [T0], "vrp": [0.4]})
        _, eq, acct = SP.backtest(ch, d, feats, SPEC, vrp_min=0.5, period=(T0, E))
        self.assertTrue(acct.is_empty())
        self.assertEqual(set(eq["equity"].to_list()), {25_000.0})
        _, eq, acct = SP.backtest(ch, d, feats, SPEC, vrp_min=0.3, period=(T0, E))
        self.assertEqual(acct["n"].to_list(), [2])

    def test_round_stats_vs_csp_by_hand(self):
        d, tr, paths = run([100] * 5, self.LATER)
        _, acct = SP.simulate(tr, paths, d, SPEC, T0, E)
        r = SP.round_stats(acct, SP.Chains(SP.enrich(puts(self.LATER), d)), SPEC).row(0, named=True)
        self.assertAlmostEqual(r["spread_roc"], (75 - 1.3) / 427.6)
        # 同一短腿 80 单卖：mid 1.25 − 0.5 × 半个价差 0.05 = 1.225，占用 80 × 100
        self.assertAlmostEqual(r["csp_roc"], (122.5 - 0.65) / 8_000)
        self.assertAlmostEqual(r["be_otm"], 1 - (80 - 0.75) / 100)
        self.assertAlmostEqual(r["long_otm"], 0.25)


if __name__ == "__main__":
    unittest.main()
