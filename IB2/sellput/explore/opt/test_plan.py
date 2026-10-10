"""plan.py / strategy.py 的离线单测：手搭的小期权链（enrich 打桩成直接给 mid / F / delta），核对 #41 加进来的实盘规则。
  按档出场  stream_of：VIX_STOP_TIERS 的多天流换成 VIX 停损（spy_fri2、1 天流、其余档不变）；VS 系不含 iwm_mon1
  VIX 停损  mode="close"：开仓日之后、到期前、此刻 VIX > 30 才进 stop_close
  改价底线  floor_credit_per_share：iwm_mon1 / iwm_mon2 = 限价（不追），其余 = mid − 1.0 × 半价差
运行（opt 目录）：python -m unittest -v test_plan.py
"""
import math
import unittest
from datetime import date
from unittest.mock import patch

import polars as pl

import plan as P
import strategy as S

F = 250.0


def chain(exps, F=F):
    """put 链：行权价 200–260 步长 1，delta = −1 / (1 + e^{−(K−F)/3})，mid = 10 × |delta|，每腿半价差 0.02。"""
    rows = []
    for e in exps:
        for k in range(200, 261):
            d = -1 / (1 + math.exp(-(k - F) / 3))
            m = 10 * abs(d)
            rows.append(dict(expiration=e, right="P", strike=float(k), bid=m - 0.02, ask=m + 0.02))
    return pl.DataFrame(rows)


def fake_enrich(q):
    return q.with_columns(mid=(pl.col("bid") + pl.col("ask")) / 2, F=pl.lit(F),
                          delta=-1 / (1 + (-(pl.col("strike") - F) / 3).exp()))


class StopByTier(unittest.TestCase):
    def test_multiday_streams_use_vix_stop(self):
        for t in S.VIX_STOP_TIERS:
            for n in S.TIERS[t]:
                s, base = S.stream_of(t, n), S.STREAMS[n]
                if base.h >= 2 and n != "spy_fri2_d15_w2":
                    self.assertIsNone(s.stop, (t, n))
                    self.assertEqual(s.vix_stop, 30.0, (t, n))
                else:
                    self.assertEqual(s, base, (t, n))

    def test_other_tiers_unchanged(self):
        for t in ("R1", "B4"):
            for n in S.TIERS.get(t, {}):
                self.assertEqual(S.stream_of(t, n), S.STREAMS[n], (t, n))

    def test_vs_tiers_drop_iwm_mon1(self):
        for t in ("VS1", "VS15", "VSC15"):
            self.assertNotIn("iwm_mon1_d25_w8", S.TIERS[t])


class VixStop(unittest.TestCase):
    TODAY = date(2026, 10, 5)                      # 周一

    def pos(self, opened):
        return dict(stream="iwm_fri2_d25_w2", sym="IWM", expiration=date(2026, 10, 6), short=247.0, long=242.0, qty=3,
                    credit=55.0, max_loss=445.0, opened=opened)

    def run_close(self, vix, opened):
        with patch.object(P, "enrich", fake_enrich):
            return P.plan("VS15", self.TODAY, {"IWM": chain([date(2026, 10, 6)]), "SPY": chain([date(2026, 10, 6)])}, vix, 25_000,
                          [self.pos(opened)], vix3m=vix, spots={"IWM": F, "SPY": F}, vix_prev=vix, vix3m_prev=vix, mode="close",
                          rv20=0.15)

    def test_triggers_above_threshold_after_open_day(self):
        r = self.run_close(31.0, date(2026, 10, 2))
        self.assertEqual(len(r["stop_close"]), 1)
        self.assertIn("VIX 灾难停损", r["stop_close"][0]["reason"])

    def test_no_trigger_at_or_below_threshold(self):
        self.assertEqual(self.run_close(30.0, date(2026, 10, 2))["stop_close"], [])

    def test_no_trigger_on_open_day(self):
        self.assertEqual(self.run_close(35.0, self.TODAY)["stop_close"], [])


class ChaseFloor(unittest.TestCase):
    def open_orders(self, today, exps, tier="VS15"):
        with patch.object(P, "enrich", fake_enrich), patch.object(P, "fomc_ok", lambda s, t, e: True):
            r = P.plan(tier, today, {"IWM": chain(exps), "SPY": chain(exps)}, 15.0, 1_000_000, vix3m=18.0,
                       spots={"IWM": F, "SPY": F}, vix_prev=15.0, vix3m_prev=18.0, mode="open", rv20=0.15)
        return {o["stream"]: o for o in r["open"]}

    def test_monday_streams_do_not_chase(self):
        o = self.open_orders(date(2026, 10, 5), [date(2026, 10, 6), date(2026, 10, 7)], tier="L1")   # VS 系已去掉 iwm_mon1
        self.assertTrue({"iwm_mon1_d25_w8", "iwm_mon2_d10_w8"} <= set(o), o.keys())
        for n in ("iwm_mon1_d25_w8", "iwm_mon2_d10_w8"):
            self.assertEqual(o[n]["floor_credit_per_share"], o[n]["limit_credit_per_share"], n)

    def test_friday_iwm_chases_to_full_spread(self):
        o = self.open_orders(date(2026, 10, 2), [date(2026, 10, 5), date(2026, 10, 6)])["iwm_fri2_d25_w2"]
        self.assertAlmostEqual(o["floor_credit_per_share"], o["mid"] - 0.04, delta=0.011)   # 两腿半价差各 0.02
        self.assertLess(o["floor_credit_per_share"], o["limit_credit_per_share"])
        self.assertIn("VIX > 30", o["exit"])


if __name__ == "__main__":
    unittest.main()
