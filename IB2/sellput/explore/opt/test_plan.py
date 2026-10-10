"""plan.py / strategy.py 的离线单测：手搭的小期权链（enrich 打桩成直接给 mid / F / delta），核对 #41 加进来的实盘规则。
  按档出场  stream_of：VIX 停损撤回后各档都是 STREAMS 原定义（收盘 2 倍停损）；VS 系含 iwm_mon1
  VIX 停损  mode="close"（补丁临时挂到 VS15）：开仓日之后、到期前、此刻 VIX > 30 才进 stop_close
  改价底线  floor_credit_per_share：iwm_mon1 / iwm_mon2 = 限价（不追），其余 = mid − 1.0 × 半价差
  指数替代  INDEX_VEHICLE：传了 SPXW 链且张数 ≥ INDEX_MIN_QTY 就开 SPXW，否则 SPY；SPXW 到期现金结算、不进买回短腿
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


def chain(exps, F=F, x=1):
    """put 链：行权价 0.8F–1.04F 步长 x，delta = −1 / (1 + e^{−(K−F)/(3x)})，mid = 10x × |delta|，每腿半价差 0.02x。
    x = 1 是 F = 250 的 ETF 链（行权价 200–260）；x = 10 当作 SPXW（名义约 10 倍）。"""
    rows = []
    for e in exps:
        for k in range(round(0.8 * F), round(1.04 * F) + 1, x):
            d = -1 / (1 + math.exp(-(k - F) / (3 * x)))
            m = 10 * x * abs(d)
            rows.append(dict(expiration=e, right="P", strike=float(k), bid=m - 0.02 * x, ask=m + 0.02 * x, F0=F, x=x))
    return pl.DataFrame(rows)


def fake_enrich(q):
    return q.with_columns(mid=(pl.col("bid") + pl.col("ask")) / 2, F=pl.col("F0").cast(pl.Float64),
                          delta=-1 / (1 + (-(pl.col("strike") - pl.col("F0")) / (3 * pl.col("x"))).exp()))


# VIX 停损 2026-10-10 撤回后没有档使用（strategy.VIX_STOP_TIERS 为空）；执行逻辑仍在，VixStop 用补丁临时给 VS15 挂上
VS15_VIX = {"VS15": {n: dict(stop=None, vix_stop=30.0) for n in S.TIERS["VS15"]
                     if S.STREAMS[n].h >= 2 and n != "spy_fri2_d15_w2"}}


class StopByTier(unittest.TestCase):
    def test_all_tiers_use_close_stop(self):
        self.assertEqual(S.STOP_BY_TIER, {})
        for t in ("VS15", "VS1", "L1", "R1", "B4"):
            for n in S.TIERS.get(t, {}):
                self.assertEqual(S.stream_of(t, n), S.STREAMS[n], (t, n))

    def test_vs_tiers_keep_iwm_mon1(self):          # 记录 29：修正数据后复查，恢复 iwm_mon1
        for t in ("VS1", "VS15", "VSC15"):
            self.assertIn("iwm_mon1_d25_w8", S.TIERS[t])


class VixStop(unittest.TestCase):
    TODAY = date(2026, 10, 5)                      # 周一

    def pos(self, opened):
        return dict(stream="iwm_fri2_d25_w2", sym="IWM", expiration=date(2026, 10, 6), short=247.0, long=242.0, qty=3,
                    credit=55.0, max_loss=445.0, opened=opened)

    def run_close(self, vix, opened):
        with patch.object(P, "enrich", fake_enrich), patch.dict(S.STOP_BY_TIER, VS15_VIX):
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
        o = self.open_orders(date(2026, 10, 5), [date(2026, 10, 6), date(2026, 10, 7)], tier="L1")
        self.assertTrue({"iwm_mon1_d25_w8", "iwm_mon2_d10_w8"} <= set(o), o.keys())
        for n in ("iwm_mon1_d25_w8", "iwm_mon2_d10_w8"):
            self.assertEqual(o[n]["floor_credit_per_share"], o[n]["limit_credit_per_share"], n)

    def test_friday_iwm_chases_to_full_spread(self):
        o = self.open_orders(date(2026, 10, 2), [date(2026, 10, 5), date(2026, 10, 6)])["iwm_fri2_d25_w2"]
        self.assertAlmostEqual(o["floor_credit_per_share"], o["mid"] - 0.04, delta=0.011)   # 两腿半价差各 0.02
        self.assertLess(o["floor_credit_per_share"], o["limit_credit_per_share"])
        self.assertIn("≥ 3 × 权利金", o["exit"])          # 收盘 2 倍停损（VIX 停损已撤回）


class IndexVehicle(unittest.TestCase):
    FRI = date(2026, 10, 2)
    EXPS = (date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 9))

    def opens(self, equity, spxw=True):
        ch = {"IWM": chain(self.EXPS), "SPY": chain(self.EXPS)}
        if spxw:
            ch["SPXW"] = chain(self.EXPS, F=2500.0, x=10)
        with patch.object(P, "enrich", fake_enrich), patch.object(P, "fomc_ok", lambda s, t, e: True):
            r = P.plan("VS15", self.FRI, ch, 15.0, equity, vix3m=18.0, spots={"IWM": F, "SPY": F}, vix_prev=15.0, vix3m_prev=18.0,
                       mode="close", rv20=0.15)
        return {o["stream"]: o for o in r["open"]}, r["skip"]

    def test_large_account_opens_spxw(self):
        o, skip = self.opens(1_000_000)
        n = "spy_fri2_d15_w2"                                   # VS15 比例 0.19 × 1.5：$1M 开得出几十张 SPXW
        self.assertEqual(o[n]["sym"], "SPXW")
        self.assertGreaterEqual(o[n]["qty"], S.INDEX_MIN_QTY)
        self.assertGreater(o[n]["short"], 2000)                 # 行权价在指数的量级
        self.assertNotIn("买回短腿", o[n]["exit"])
        self.assertEqual(o["spy_fri5_d20_w8"]["sym"], "SPY")   # 不在 INDEX_VEHICLE
        self.assertFalse(any(x.startswith("spy_fri5_d20_w8: SPXW") for x in skip), skip)

    def test_small_account_falls_back_to_spy(self):
        o, skip = self.opens(25_000)
        self.assertEqual(o["spy_fri2_d15_w2"]["sym"], "SPY")
        self.assertTrue(any(x.startswith("spy_fri2_d15_w2: SPXW 只开得出") for x in skip), skip)

    def test_no_spxw_chain_keeps_spy(self):
        o, _ = self.opens(1_000_000, spxw=False)
        self.assertEqual(o["spy_fri2_d15_w2"]["sym"], "SPY")

    def test_spxw_expiry_is_cash_settled(self):
        p = dict(stream="spy_fri2_d15_w2", sym="SPXW", expiration=self.FRI, short=2480.0, long=2430.0, qty=10, credit=900.0,
                 max_loss=4100.0, opened=date(2026, 9, 29))
        with patch.object(P, "enrich", fake_enrich):
            r = P.plan("VS15", self.FRI, {"SPY": chain(self.EXPS), "SPXW": chain([self.FRI], F=2475.0, x=10)}, 15.0, 1_000_000, [p],
                       mode="close", vix3m=18.0, spots={"IWM": F, "SPY": F}, vix_prev=15.0, vix3m_prev=18.0, rv20=0.15)
        self.assertEqual(r["close_before_expiry"], [])
        self.assertIn("现金结算", r["settle_at_expiry"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
