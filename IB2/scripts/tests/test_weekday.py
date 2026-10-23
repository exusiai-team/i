"""scripts/plugin/weekday.py 的机制：选腿、尾部预算定仓、平静时放宽上限、止盈止损、到期买回、门槛、交易日推算；
以及各档参数文件（strategy/ 下继承 WeekdaySpreads 的）都能构造、流都在 STREAMS 里。盘口是手写的小链，只检验规则。"""
import unittest
from datetime import date

import numpy as np
import polars as pl

from scripts.engine.contract import Leg, OptionContract
from scripts.plugin import registry
from scripts.plugin import weekday as W
from scripts.plugin.greeks import black76

E = date(2026, 10, 16)


def chain(F=200.0, ks=(190.0, 192.0, 194.0, 196.0, 198.0, 200.0, 202.0), T=3 / 365, sig=0.2):
    rows = []
    for k in ks:
        p = float(black76(F, k, T, sig, False))
        c = float(black76(F, k, T, sig, True))
        rows += [(E, k, "P", round(p - 0.02, 2), round(p + 0.02, 2)), (E, k, "C", round(c - 0.02, 2), round(c + 0.02, 2))]
    return pl.DataFrame(rows, schema=["expiration", "strike", "right", "bid", "ask"], orient="row")


class Select(unittest.TestCase):
    def test_short_by_delta_long_below_width(self):
        legs, F = W.select_spread(chain(), E, delta=0.25, width=0.02, T=3 / 365, df=1.0)
        self.assertAlmostEqual(F, 200.0, delta=0.05)
        s, l = legs
        self.assertEqual((s.ratio, l.ratio), (-1, +1))
        self.assertEqual(s.contract.strike, 198.0)        # 3 天 20% 波动下 198P 的 Δ 最接近 −0.25
        self.assertEqual(l.contract.strike, 194.0)        # 198 − 2% × 200 = 194

    def test_no_expiry_returns_none(self):
        self.assertIsNone(W.select_spread(chain(), date(2026, 10, 23), 0.25, 0.02, 3 / 365, 1.0))

    def test_no_lower_strike_returns_none(self):
        self.assertIsNone(W.select_spread(chain(ks=(198.0, 200.0, 202.0)), E, 0.25, 0.20, 3 / 365, 1.0))


S = OptionContract("IWM", E, 200.0, "P")
L = OptionContract("IWM", E, 196.0, "P")
SPREAD = (Leg(S, -1), Leg(L, +1))


class Tail(unittest.TestCase):
    def test_budget_caps_qty(self):
        # 同跌 3%：现价 200 → 194，每组亏 400；上限 c = 0.5 × sqrt(3/12) = 0.25 × 权益 10000 = 2500 → 最多 6 组
        q = W.tail_qty(SPREAD, {"IWM": 200.0, "SPY": 500.0}, book=[], scen=((0.03, 0.03),), caps=(0.25,), equity=10_000)
        self.assertEqual(q, 6)

    def test_existing_book_uses_budget(self):
        q = W.tail_qty(SPREAD, {"IWM": 200.0, "SPY": 500.0}, book=[(SPREAD, 3)], scen=((0.03, 0.03),), caps=(0.25,),
                       equity=10_000)
        self.assertEqual(q, 3)

    def test_unbounded_when_no_loss(self):
        q = W.tail_qty(SPREAD, {"IWM": 210.0, "SPY": 500.0}, book=[], scen=((0.01, 0.01),), caps=(0.1,), equity=10_000)
        self.assertIsNone(q)

    def test_cap_table(self):
        caps = W.cap_table(0.50, ((0.03, 0.03), (0.12, 0.10), (0.20, 0.01)))
        np.testing.assert_allclose(caps, (0.25, 0.5, 0.5))

    def test_xsp_uses_spy_drop(self):
        # #41 记录 54：XSP 跟 SPY 一样用 SPY 的跌幅，MRUT 跟 IWM 一样用 IWM 的跌幅
        x = (Leg(OptionContract("XSP", E, 200.0, "P"), -1), Leg(OptionContract("XSP", E, 196.0, "P"), +1))
        m = (Leg(OptionContract("MRUT", E, 200.0, "P"), -1), Leg(OptionContract("MRUT", E, 196.0, "P"), +1))
        spots = {"IWM": 200.0, "SPY": 200.0, "MRUT": 200.0, "XSP": 200.0}
        # IWM 跌 0、SPY 跌 3%：XSP 每组亏 400 → 上限 2500 / 400 = 6；MRUT 不亏 → 不受限
        self.assertEqual(W.tail_qty(x, spots, [], ((0.0, 0.03),), (0.25,), 10_000), 6)
        self.assertIsNone(W.tail_qty(m, spots, [], ((0.0, 0.03),), (0.25,), 10_000))
        self.assertEqual(W.tail_qty(m, spots, [], ((0.03, 0.0),), (0.25,), 10_000), 6)

    def test_calm_caps(self):
        scen = ((0.03, 0.03), (0.12, 0.12))
        t = W.Tier({}, 0.5, W.VOL, (0.047, 1.25))
        # 波动 = τ / 2 → 倍数 clip(2, 1, 1.25) = 1.25，只放宽跌 3% 那格
        np.testing.assert_allclose(W.calm_caps((0.2, 0.5), t, W.VOL[0] / 2, scen), (0.25, 0.5))
        # 波动高于 τ → 倍数夹到 1，不收紧
        np.testing.assert_allclose(W.calm_caps((0.2, 0.5), t, W.VOL[0] * 2, scen), (0.2, 0.5))
        self.assertEqual(W.calm_caps((0.2, 0.5), W.Tier({}, 0.5, W.VOL), 0.1, scen), (0.2, 0.5))


class Exits(unittest.TestCase):
    def test_take_profit_and_stop(self):
        # 收 1.00：平仓成本 0.60 → 赚 40% ≥ 30%；成本 3.10 → 亏 2.1 倍 ≥ 2 倍
        self.assertEqual(W.exit_signal(credit=1.0, cost=0.60, tp=0.3, stop=2.0), "tp")
        self.assertEqual(W.exit_signal(credit=1.0, cost=3.10, tp=0.3, stop=2.0), "stop")
        self.assertIsNone(W.exit_signal(credit=1.0, cost=1.50, tp=0.3, stop=2.0))
        self.assertIsNone(W.exit_signal(credit=1.0, cost=0.10, tp=None, stop=2.0))

    def test_tier_stop_override(self):
        s = W.STREAMS["iwm_fri2_d25_w2"]
        self.assertEqual(W.stream_stop(s, W.Tier({})), 2.0)            # 默认用流自己的停损
        self.assertIsNone(W.stream_stop(s, W.Tier({}, stop=None)))      # 不设停损
        self.assertEqual(W.stream_stop(s, W.Tier({}, stop=3.0)), 3.0)

    def test_stop_hit_basis(self):
        # 收 0.33、宽 4.5：2 倍权利金 → 成本 ≥ 0.99 触发；50% 最大亏损 → 亏 ≥ 0.5 × 4.17 = 2.085，成本 ≥ 2.415 触发
        self.assertTrue(W.stop_hit(0.33, 1.15, 4.5, 2.0, "credit"))
        self.assertFalse(W.stop_hit(0.33, 0.98, 4.5, 2.0, "credit"))
        self.assertFalse(W.stop_hit(0.33, 1.15, 4.5, 0.5, "maxloss"))
        self.assertTrue(W.stop_hit(0.33, 2.42, 4.5, 0.5, "maxloss"))
        self.assertFalse(W.stop_hit(0.33, 9.0, 4.5, None, "credit"))
        self.assertEqual(W.Tier({}).stop_basis, "credit")
        self.assertFalse(W.Tier({}).stop_mid)

    def test_xstop_level(self):
        # #41 记录 63：到期日盘中条件单的触发价 = 收盘停损线换成平仓成本：收 0.33、2 倍权利金 → 0.99；50% 最大亏损（宽 4.5）→ 2.415
        self.assertAlmostEqual(W.xstop_level(0.33, 4.5, 2.0, "credit"), 0.99)
        self.assertAlmostEqual(W.xstop_level(0.33, 4.5, 0.5, "maxloss"), 2.415)
        s = W.STREAMS["iwm_fri2_d25_w2"]
        self.assertIsNone(W.xstop_mult(s, W.Tier({})))                       # 默认不设
        self.assertEqual(W.xstop_mult(s, W.Tier({}, xstop="stream")), 2.0)   # 沿用该档的收盘停损倍数
        self.assertEqual(W.xstop_mult(s, W.Tier({}, stop=3.0, xstop="stream")), 3.0)
        self.assertIsNone(W.xstop_mult(s, W.Tier({}, stop=None, xstop="stream")))
        self.assertEqual(W.xstop_mult(s, W.Tier({}, xstop=3.0)), 3.0)

    def test_xstop_times_only_when_set(self):
        from strategy import vs15
        d = date(2026, 10, 13)
        self.assertNotIn(W.XSTOP_START, vs15.VS15("VS15").times(d))
        self.assertIn(W.XSTOP_START, vs15.VS15("VS15XE").times(d))

    def test_entry_at_per_stream(self):
        # #41 记录 73：Tier.at 按流覆盖盘中开仓时刻，没列的流照旧
        from datetime import time
        mon, fri = W.STREAMS["iwm_mon1_d25_w8"], W.STREAMS["iwm_fri2_d25_w2"]
        t = W.Tier({}, at={"iwm_mon1_d25_w8": time(9, 45)})
        self.assertEqual(W.entry_at(mon, t), time(9, 45))
        self.assertEqual(W.entry_at(fri, t), W.ENTRY["IWM"])
        self.assertEqual(W.entry_at(mon, W.Tier({})), W.ENTRY["IWM"])
        self.assertEqual(W.entry_at(W.STREAMS["spy_fri2_d15_w2"], t), W.ENTRY["SPY"])

    def test_entry_at_times_and_needs(self):
        from datetime import time
        d = date(2026, 10, 12)
        base, am = registry.get("VS15"), registry.get("VS15AM")
        self.assertNotIn(time(9, 45), base.times(d))
        self.assertIn(time(9, 45), am.times(d))
        self.assertEqual(base.needs()["IWM"].minutes, (W.ENTRY["IWM"], W.ENTRY["SPY"]))     # 没设 at 的档不变
        self.assertIn(time(9, 45), am.needs()["IWM"].minutes)
        self.assertIn(time(9, 45), am.needs()["SPY"].minutes)        # 尾部情景参考价要两边该分钟的远期
        self.assertEqual(am.times(d), tuple(sorted(am.times(d))))

    def test_entry_at_rejects_limit_chase(self):
        # 限价单的挂单时段与补单时刻按 13:30 定，改了开仓时刻的流不能套用
        from datetime import time
        with self.assertRaises(ValueError):
            W.check_at(W.Tier({}, entry=(0.5, False), at={"iwm_mon1_d25_w8": time(9, 45)}))
        W.check_at(W.Tier({}, entry=(0.5, False)))
        W.check_at(W.Tier({}, at={"iwm_mon1_d25_w8": time(9, 45)}))

    def test_limit_till(self):
        from datetime import time
        self.assertEqual(W.limit_till(W.Tier({}), "IWM"), W.LIMIT_TILL["IWM"])
        self.assertEqual(W.limit_till(W.Tier({}, entry_till=time(15, 0)), "IWM"), time(15, 0))
        self.assertEqual(W.limit_till(W.Tier({}, entry_till=time(15, 0)), "SPY"), W.LIMIT_TILL["SPY"])   # 只改 IWM

    def test_entry_limit_price(self):
        # 卖 200P（1.00 / 1.10）买 196P（0.40 / 0.46）：对手价 −1.00 + 0.46 = −0.54，中间价 −1.05 + 0.43 = −0.62
        b, a = np.array([1.00, 0.40]), np.array([1.10, 0.46])
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 0.0), -0.62)
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 0.5), -0.58)
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 1.0), -0.54)
        # 半分钱向少收的方向取整：中间价 −0.625 → −0.62
        self.assertAlmostEqual(W.entry_limit(SPREAD, np.array([1.00, 0.40]), np.array([1.11, 0.46]), 0.0), -0.62)
        self.assertIsNone(W.entry_limit(SPREAD, np.array([np.nan, 0.40]), a, 0.0))

    def test_thin_premium_gate(self):
        # #41 记录 58：cw 低于该流之前候选 cw 的 q 分位数就不开；之前不足 n 笔时照常开
        hist = [0.05, 0.06, 0.07, 0.08, 0.09, 0.10]
        self.assertFalse(W.thin_skip(0.01, hist[:5], (1 / 3, 6)))          # 暖身：之前只有 5 笔
        q = float(np.quantile(hist, 1 / 3))                                  # 0.0667
        self.assertTrue(W.thin_skip(0.066, hist, (1 / 3, 6)))
        self.assertFalse(W.thin_skip(0.067, hist, (1 / 3, 6)))
        self.assertFalse(W.thin_skip(q, hist, (1 / 3, 6)))                  # 等于分位数不跳过
        self.assertFalse(W.thin_skip(0.0, hist, None))                      # 不设门槛
        self.assertIsNone(W.Tier({}).thin)

    def test_spread_cw(self):
        # 卖 200P 买 196P，对手价净价 −0.54：权利金 / 宽度 = 0.54 / 4
        self.assertAlmostEqual(W.spread_cw(SPREAD, -0.54), 0.135)

    def test_buyback_band(self):
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=199.0))
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.4))      # 短腿上方 0.25% 内
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.6))
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=195.0))     # 两腿都价内：任其交割


class Index(unittest.TestCase):
    """#41 记录 54：Tier.index 把 ETF 流换成现金结算的迷你指数期权（该到期星期已挂牌时）。"""

    def test_trade_sym(self):
        ix = {"IWM": "MRUT", "SPY": "XSP"}
        fri, tue = date(2023, 12, 29), date(2024, 1, 2)
        self.assertEqual(W.trade_sym(ix, "IWM", tue), "MRUT")                 # MRUT 周二 2023-12-26 起
        self.assertEqual(W.trade_sym(ix, "IWM", date(2023, 12, 19)), "IWM")   # 挂牌前照旧（再由 RUTW 补位规则处理）
        self.assertEqual(W.trade_sym(ix, "IWM", date(2021, 3, 5)), "IWM")     # MRUT 周五 2021-03-12 起
        self.assertEqual(W.trade_sym(ix, "IWM", fri), "MRUT")
        self.assertEqual(W.trade_sym(ix, "SPY", date(2022, 10, 4)), "XSP")    # XSP 周二 2022-10-04 起
        self.assertEqual(W.trade_sym(ix, "SPY", date(2022, 9, 27)), "SPY")
        self.assertEqual(W.trade_sym({"IWM": "MRUT"}, "SPY", tue), "SPY")    # 只换 IWM
        self.assertEqual(W.trade_sym(None, "IWM", tue), "IWM")
        self.assertEqual(W.trade_sym(ix, "RUTW", tue), "RUTW")

    def test_cash_settled_not_bought_back(self):
        for u in ("RUTW", "MRUT", "XSP"):
            self.assertIn(u, W.CASH_INDEX)

    def test_needs_only_when_used(self):
        self.assertNotIn("MRUT", registry.get("VS15").needs())
        n = registry.get("VS15IX").needs()
        from scripts import spec
        self.assertEqual((n["MRUT"].eod_minute, n["XSP"].eod_minute), (spec.MARKET_CLOSE, spec.MARKET_CLOSE))   # 记录 55
        self.assertNotIn("XSP", registry.get("VS15IXR").needs())
        self.assertNotIn("MRUT", registry.get("VS15IXS").needs())


class Gates(unittest.TestCase):
    def test_vix_ts_fomc(self):
        fri = W.STREAMS["iwm_fri2_d25_w2"]
        self.assertTrue(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=20, vix3m=22))
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=31, vix3m=35))
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=22, vix3m=21))   # 倒挂
        self.assertFalse(W.gate_ok(fri, date(2025, 3, 14), date(2025, 3, 19), vix=15, vix3m=20))  # 持有期含 FOMC 03-19
        mon1 = W.STREAMS["iwm_mon1_d25_w8"]
        self.assertTrue(W.gate_ok(mon1, date(2025, 3, 17), date(2025, 3, 18), vix=15, vix3m=None))  # 1 天流不查 FOMC / 期限结构
        self.assertTrue(W.gate_ok(fri, date(2025, 3, 7), date(2025, 3, 11), vix=22, vix3m=21, ts=False))  # 不查期限结构的档

    def test_normal_gap(self):
        self.assertEqual(W.normal_gap(4, 1), 3)
        self.assertEqual(W.normal_gap(4, 2), 4)
        self.assertEqual(W.normal_gap(3, 6), 8)
        self.assertEqual(W.normal_gap(4, 3), 5)                  # 周五 → 周三（#41 记录 66）

    def test_fri_wed_stream(self):
        # #41 记录 66：周五 → 周三，与 iwm_fri2_d25_w2 同 Δ、宽度、停损，只差到期；周三挂牌前开 RUTW 补位
        a, b = W.STREAMS["iwm_fri3_d25_w2"], W.STREAMS["iwm_fri2_d25_w2"]
        self.assertEqual((a.sym, a.weekday, a.h), ("IWM", 4, 3))
        self.assertEqual((a.delta, a.width, a.tp, a.stop), (b.delta, b.width, b.tp, b.stop))
        self.assertIn((4, 3), W.FILL_SLOTS)
        self.assertTrue(W.gate_ok(a, date(2025, 3, 7), date(2025, 3, 12), vix=20, vix3m=22))
        self.assertFalse(W.gate_ok(a, date(2025, 3, 14), date(2025, 3, 19), vix=15, vix3m=20))   # 周三 FOMC 那周不开

    def test_fill_sym(self):
        # #41 记录 78：IWM 该到期星期几挂牌前，fill = True 开 RUTW 补位，fill = False 不开（只做 IWM）
        mon1, mon2, fri2 = (W.STREAMS[n] for n in ("iwm_mon1_d25_w8", "iwm_mon2_d10_w8", "iwm_fri2_d25_w2"))
        tue_old, tue_new = date(2024, 4, 16), date(2024, 4, 23)
        self.assertEqual(W.fill_sym(fri2, "IWM", tue_old, True), "RUTW")
        self.assertIsNone(W.fill_sym(fri2, "IWM", tue_old, False))
        self.assertEqual(W.fill_sym(fri2, "IWM", tue_new, False), "IWM")
        self.assertEqual(W.fill_sym(mon1, "IWM", tue_new, True), "IWM")
        self.assertIsNone(W.fill_sym(mon2, "IWM", date(2021, 10, 6), False))       # 周三 2021-10-13 起
        self.assertEqual(W.fill_sym(mon2, "IWM", date(2021, 10, 13), False), "IWM")
        spy = W.STREAMS["spy_fri2_d15_w2"]
        self.assertEqual(W.fill_sym(spy, "SPY", tue_old, False), "SPY")            # SPY 不受影响
        self.assertEqual(W.fill_sym(fri2, "MRUT", tue_old, False), "MRUT")         # Tier.index 已换成迷你指数的照旧

    def test_alt_of(self):
        # #41 记录 82：只做 IWM 的档，IWM 周二到期挂牌前 iwm_fri2 改开 IWM 自己的周五 → 周一（同 Δ、同宽度）
        fri2, fri1 = W.STREAMS["iwm_fri2_d25_w2"], W.STREAMS["iwm_fri1_d25_w2"]
        self.assertEqual((fri1.sym, fri1.weekday, fri1.h, fri1.delta, fri1.width), ("IWM", 4, 1, fri2.delta, fri2.width))
        t = W.Tier({"iwm_fri2_d25_w2": 0.3}, fill=False, alt={"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"})
        self.assertIs(W.alt_of(fri2, t), fri1)
        self.assertIsNone(W.alt_of(fri2, W.Tier({"iwm_fri2_d25_w2": 0.3}, fill=False)))     # 默认不设
        self.assertIsNone(W.alt_of(W.STREAMS["iwm_mon1_d25_w2"], t))                         # 没列的流照旧不开
        class Fill(W.WeekdaySpreads):
            VARIANTS = {"X": W.Tier({"iwm_fri2_d25_w2": 0.3}, alt={"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"})}
        with self.assertRaises(ValueError):
            Fill("X")                                                                        # 开 RUTW 补位的档不能再设 alt

    def test_vol_mult(self):
        self.assertAlmostEqual(W.vol_mult(W.VOL, 0.1763 / 2), 1.5)
        self.assertAlmostEqual(W.vol_mult(W.VOL, 0.1763 * 4), 0.5)
        self.assertEqual(W.vol_mult(None, None), 1.0)


class Tiers(unittest.TestCase):
    def test_scale(self):
        self.assertEqual(W.scale({"a": 0.26, "b": 0.77}, 1.5), {"a": 0.39, "b": 1.0})

    def test_every_weekday_variant_builds(self):
        n = 0
        for name in registry.names():
            st = registry.get(name)
            if not isinstance(st, W.WeekdaySpreads):
                continue
            n += 1
            self.assertEqual(st.name, name.split(":")[1])
            self.assertTrue(set(st.tier.weights) <= set(W.STREAMS), name)
            for c in st.caps.values():
                self.assertEqual(len(c), len(st.tier.scen), name)
        self.assertGreaterEqual(n, 21)

    def test_tail_budget_by_weekday(self):
        # 分级上限：周一、周四、周五都查；B4G：只给了周一、周五（周四不查）；C80G / 计划 C：不设
        self.assertEqual(sorted(registry.get("VS15").caps), [0, 3, 4])
        b4g = registry.get("B4G")
        self.assertEqual(sorted(b4g.caps), [0, 4])
        self.assertEqual(len(b4g.tier.scen), 11)
        self.assertEqual(registry.get("B4XG").caps[3], (0.95,) * 16)
        self.assertEqual(registry.get("C80G").caps, {})
        self.assertEqual(registry.get("PlanC").caps, {})
        self.assertFalse(registry.get("PlanC").tier.ts)

    def test_reserve_geometry(self):
        # #41 记录 60：几何按参考价归一，换个参考价放大后，到期内在价值与每组最大亏损按比例变化
        legs = W.legs_of("IWM", E, 198.0, 194.0)
        g = W.reserve_geom(legs, -0.40, 200.0)
        self.assertAlmostEqual(g[0], 0.99)
        self.assertAlmostEqual(g[1], 0.97)
        self.assertAlmostEqual(g[2], (4.0 - 0.40) * 100 / (200.0 * 100))
        [(lg, q)] = W.reserve_leg(g, 220.0, E, "IWM", budget=3960.0)
        self.assertAlmostEqual(lg[0].contract.strike, 217.8)
        self.assertAlmostEqual(lg[1].contract.strike, 213.4)
        self.assertAlmostEqual(q, 3960.0 / (3.6 * 1.1 * 100))           # 每组最大亏损按 220 / 200 放大
        # 同跌 12%：虚拟仓位按满宽度计入尾部账本，削掉另一单可开的张数
        other = W.legs_of("SPY", E, 500.0, 420.0)
        spots, scen, caps = {"IWM": 220.0, "SPY": 500.0}, ((0.12, 0.12),), (0.5,)
        free = W.tail_qty(other, spots, [], scen, caps, 100_000)
        held = W.tail_qty(other, spots, [(lg, q)], scen, caps, 100_000)
        self.assertEqual(free, 8)                                          # 50k / (500 × 12% × 100) = 8.3
        self.assertEqual(held, 7)                                          # 虚拟 10 组 × 宽 4.4 × 100 = 4.4k → 45.6k / 6k = 7.6

    def test_legacy_weights(self):
        # 旧链 opt/strategy.py 的连乘顺序：C × 0.8、周一→周二 × 0.25；B4 = round(B2 × 1.05, 4) × 1.14 + iwm_fri2
        w = registry.get("C80G").tier.weights
        self.assertAlmostEqual(w["iwm_fri1_w4"], 0.48)
        self.assertAlmostEqual(w["iwm_mon1_w4"], 0.06)
        b = registry.get("B4G").tier.weights
        self.assertEqual(list(b)[-1], "iwm_fri2")
        self.assertAlmostEqual(b["iwm_fri1_w4"], 0.62244)
        self.assertAlmostEqual(b["iwm_mon1"], 0.017955)
        self.assertAlmostEqual(registry.get("B4XG").tier.weights["iwm_fri2"], 0.11)


class CrossAsset(unittest.TestCase):
    """#97：IWMW 搬到其它标的——各标的的开仓时刻、按波动倍数放大的尾部情景、按标的的挂牌日、持有 N 个交易日后收盘平。"""

    def test_entry_at_by_symbol(self):
        from datetime import time
        from scripts import spec
        t = W.Tier({})
        self.assertEqual(W.entry_at(W.STREAMS["qqq_fri2_d25_w2"], t), time(15, 50))     # QQQ 只有 15:00–16:00 的分钟报价
        self.assertEqual(W.entry_at(W.STREAMS["soxl_fri5_d25_w2"], t), time(13, 30))
        self.assertEqual(W.entry_at(W.STREAMS["gld_fri1_d25_w2"], t), spec.MARKET_CLOSE)  # 只有 EOD：收盘开
        self.assertEqual(W.limit_till(t, "QQQ"), time(15, 59))
        self.assertEqual(W.limit_till(t, "SOXL"), time(13, 59))

    def test_streams_written_as_iwm(self):
        # 各标的的流都按 IWM 的写（Δ 0.25、宽 2%），名字规则与 IWMW 的流相同
        for sym in W.XSYMS:
            s = W.STREAMS[W.xname(sym, 4, 2)]
            self.assertEqual((s.sym, s.weekday, s.h, s.delta, s.width), (sym, 4, 2, 0.25, 0.02))
        self.assertEqual(W.xname("IWM", 4, 2), "iwm_fri2_d25_w2")
        self.assertEqual(W.xname("SOXL", 0, 1), "soxl_mon1_d25_w2")

    def test_rv20_and_k(self):
        from datetime import timedelta
        rng = np.random.default_rng(0)
        d = [date(2024, 2, 1) + timedelta(days=i) for i in range(30)]
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 30)))
        base = W.rv20(d, c)
        x = np.diff(np.log(c[-21:]))
        self.assertAlmostEqual(base, float(np.sqrt(np.var(x, ddof=1) * 252)))
        # 拆股：生效日以前的成交价 × 3（market.SPLITS 还原后的样子），rv20 换回连续价格，结果不变
        split = d[20]
        raw = np.where([x < split for x in d], c * 3, c)
        self.assertAlmostEqual(W.rv20(d, raw, ((split, 3),)), base)
        self.assertGreater(W.rv20(d, raw), base * 5)                     # 不还原会算成一次暴跌
        self.assertAlmostEqual(W.adapt_k(0.40, 0.20), 2.0)
        self.assertTrue(W.needs_buyback(200.0, 196.0, 200.9, band=0.005))  # 买回带 × k
        self.assertFalse(W.needs_buyback(200.0, 196.0, 200.9))

    def test_iwmw_is_rule_on_iwm(self):
        # IWMW = 跨标的规则在 IWM 上的特例：同一个构造函数，基准标的 k ≡ 1
        from strategy import iwmw
        self.assertEqual(iwmw.VARIANTS["IWMW"], iwmw.rule("IWM"))
        self.assertTrue(iwmw.VARIANTS["IWMW"].adapt)
        self.assertEqual(iwmw.VARIANTS["QQQW"].weights, {"qqq_mon1_d25_w2": 0.4115, "qqq_fri2_d25_w2": 0.4864})

    def test_tail_beta(self):
        # 情景跌 1%：不给 beta 时 SOXL 200 → 198，每组亏 200 → 2500 / 200 = 12；beta 2 → 跌 2%，亏 400 → 6
        x = (Leg(OptionContract("SOXL", E, 200.0, "P"), -1), Leg(OptionContract("SOXL", E, 196.0, "P"), +1))
        spots = {"IWM": 200.0, "SPY": 200.0, "SOXL": 200.0}
        self.assertEqual(W.tail_qty(x, spots, [], ((0.01, 0.01),), (0.25,), 10_000), 12)            # 跌 1%：亏 200
        self.assertEqual(W.tail_qty(x, spots, [], ((0.01, 0.01),), (0.25,), 10_000, beta={"SOXL": 2.0}), 6)
        self.assertEqual(W.tail_qty(SPREAD, spots, [], ((0.01, 0.01),), (0.25,), 10_000, beta={"SOXL": 2.0}), 12)  # 只放大列了的标的

    def test_listed_ok(self):
        listed = {"QQQ": {1: date(2022, 11, 15)}}
        self.assertFalse(W.listed_ok("QQQ", date(2022, 11, 8), listed))
        self.assertTrue(W.listed_ok("QQQ", date(2022, 11, 15), listed))
        self.assertTrue(W.listed_ok("QQQ", date(2022, 11, 7), listed))       # 没列的星期几不限
        self.assertTrue(W.listed_ok("SPY", date(2020, 1, 7), listed))
        self.assertTrue(W.listed_ok("QQQ", date(2020, 1, 7), None))

    def test_hold_due(self):
        self.assertFalse(W.hold_due(10, 9, 2))
        self.assertTrue(W.hold_due(11, 9, 2))
        self.assertFalse(W.hold_due(11, 9, None))

    def test_needs_and_times(self):
        from datetime import time
        from scripts import spec

        class X(W.WeekdaySpreads):
            VARIANTS = {"Q": W.Tier({"qqq_fri2_d25_w2": 0.4}), "S": W.Tier({"soxl_fri5_d25_w2": 0.4}),
                        "G": W.Tier({"gld_fri1_d25_w2": 0.4})}
        q, s, g = X("Q").needs(), X("S").needs(), X("G").needs()
        self.assertEqual(q["QQQ"].minutes, (time(15, 50),))
        self.assertEqual((s["SOXL"].minutes, s["SOXL"].raw_dte), ((time(13, 30), time(15, 50)), 45))
        self.assertEqual(g["GLD"].minutes, ())
        self.assertEqual(q["IWM"], registry.get("VS15").needs()["IWM"])       # IWM / SPY 照旧
        d = date(2026, 10, 16)
        self.assertEqual(X("G").times(d), registry.get("IWMW").times(d))
        self.assertIn(spec.MARKET_CLOSE, X("G").times(d))

    def test_iwm_only_needs(self):
        self.assertEqual(set(registry.get("IWMW").needs()), {"IWM"})
        self.assertEqual(set(registry.get("VS15").needs()), {"IWM", "SPY", "RUTW"})      # 有 SPY 流、RUTW 补位的档照旧
        self.assertTrue(W.iwm_only(W.Tier({"iwm_fri2_d25_w2": 0.5}, fill=False, alt={"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"})))
        self.assertFalse(W.iwm_only(W.Tier({"iwm_fri2_d25_w2": 0.5})))                    # 默认 fill = True：挂牌前开 RUTW
        self.assertFalse(W.iwm_only(W.Tier({"iwm_fri2_d25_w2": 0.5}, fill=False, index={"IWM": "MRUT"})))
        self.assertFalse(W.iwm_only(W.Tier({"spy_fri2_d15_w2": 0.5}, fill=False)))

    def test_splits(self):
        from scripts.engine.market import SPLITS
        self.assertEqual(SPLITS["SOXX"], ((date(2024, 3, 7), 3),))
        self.assertEqual(SPLITS["XLE"], ((date(2025, 12, 5), 2),))
        # 2020-01 起对富途不复权 1 分钟线逐个核出的拆股（yf_daily 里全部按拆股调整过）
        self.assertEqual(SPLITS["NVDA"], ((date(2021, 7, 20), 4), (date(2024, 6, 10), 10)))
        self.assertEqual(SPLITS["TSLA"], ((date(2020, 8, 31), 5), (date(2022, 8, 25), 3)))
        self.assertEqual(SPLITS["SMH"], ((date(2023, 5, 5), 2),))


class Calendar(unittest.TestCase):
    # #97 记录 4 P2 / P3：Tier.cal，周末流按"周末后的那个周二"定到期、周五休市改周四开、半天市提前开
    days = {date(2025, 5, 22), date(2025, 5, 23), date(2025, 5, 27),              # 周一 5-26 休市（阵亡将士纪念日）
            date(2025, 6, 6), date(2025, 6, 9), date(2025, 6, 10),               # 平常的周末
            date(2025, 7, 2), date(2025, 7, 3), date(2025, 7, 7), date(2025, 7, 8)}   # 周五 7-04 休市，7-03 半天市

    def test_weekend_expiry(self):
        self.assertEqual(W.weekend_expiry(date(2025, 6, 6), self.days), date(2025, 6, 10))
        self.assertEqual(W.weekend_expiry(date(2025, 5, 23), self.days), date(2025, 5, 27))   # 周一休市：周五 → 周二，只隔 1 个交易日
        self.assertEqual(W.weekend_expiry(date(2025, 7, 3), self.days), date(2025, 7, 8))     # 周四开（周五休市）
        self.assertIsNone(W.weekend_expiry(date(2025, 5, 22), self.days))       # 周四、周五照常开盘：不是周末前最后一天
        self.assertIsNone(W.weekend_expiry(date(2025, 6, 6), self.days - {date(2025, 6, 10)}))   # 周二休市：不开

    def test_weekend_open(self):
        self.assertTrue(W.weekend_open(date(2025, 7, 3), self.days))
        self.assertFalse(W.weekend_open(date(2025, 5, 22), self.days))
        self.assertFalse(W.weekend_open(date(2025, 7, 2), self.days))

    def test_half_days(self):
        for d in (date(2024, 11, 29), date(2024, 12, 24), date(2025, 7, 3), date(2025, 11, 28), date(2025, 12, 24)):
            self.assertIn(d, W.HALF_DAYS)
        self.assertNotIn(date(2025, 7, 2), W.HALF_DAYS)

    def test_tier_cal_times_and_needs(self):
        from datetime import time
        from scripts import spec

        class X(W.WeekdaySpreads):
            VARIANTS = {"C": W.Tier({"iwm_mon1_d25_w2": 0.4, "iwm_fri2_d25_w2": 0.5}, cal=True, fill=False),
                        "N": W.Tier({"iwm_mon1_d25_w2": 0.4, "iwm_fri2_d25_w2": 0.5})}
        c, n = X("C"), X("N")
        self.assertEqual(n.needs()["IWM"].minutes, (W.ENTRY["IWM"], W.ENTRY["SPY"]))       # 不开 cal 的档不变
        self.assertEqual(c.needs()["IWM"].minutes, (W.HALF_ENTRY, W.HALF_EXPIRY_CHECK, W.ENTRY["IWM"], W.ENTRY["SPY"]))
        self.assertEqual(set(c.needs()), {"IWM"})                               # 只做 IWM（fill = False）：不要 SPY / RUTW
        self.assertEqual(c.times(date(2025, 11, 28)), (W.HALF_ENTRY, W.HALF_EXPIRY_CHECK, spec.MARKET_CLOSE))
        self.assertEqual(n.times(date(2025, 11, 28)), n.times(date(2025, 11, 21)))
        self.assertEqual(c.times(date(2025, 11, 21)), n.times(date(2025, 11, 21)))
        self.assertLess(W.HALF_LIMIT_TILL, time(13, 0))

    def test_tier_cal_rejects_unsupported(self):
        from datetime import time
        iwm = {"iwm_fri2_d25_w2": 0.5}
        W.check_cal(W.Tier(iwm, cal=True, entry=(0.5, False), fill=False))
        W.check_cal(W.Tier({"spy_fri2_d15_w2": 0.5}))                            # 没开 cal 不查
        for t in (W.Tier({"spy_fri2_d15_w2": 0.5}, cal=True, fill=False), W.Tier(iwm, cal=True, entry=(0.5, True), fill=False),
                  W.Tier(iwm, cal=True, xstop=2.0, fill=False), W.Tier(iwm, cal=True),       # 默认 fill = True：挂牌前开 RUTW
                  W.Tier(iwm, cal=True, fill=False, at={"iwm_fri2_d25_w2": time(10, 0)})):
            with self.assertRaises(ValueError):
                W.check_cal(t)


class Steps(unittest.TestCase):
    # #97 记录 11：Tier.entry_steps，限价开仓分段让价（先挂中间价，没成交再按下一段的 k 重新挂）
    def test_step_starts(self):
        from datetime import time
        st = ((0.0, time(13, 44)), (0.5, time(13, 59)))
        self.assertEqual(W.step_starts(st), (time(13, 45),))
        st3 = ((0.0, time(13, 39)), (0.25, time(13, 49)), (0.5, time(13, 59)))
        self.assertEqual(W.step_starts(st3), (time(13, 40), time(13, 50)))
        self.assertEqual(W.step_starts(None), ())

    def test_times_and_needs(self):
        from datetime import time
        iwm = {"iwm_mon1_d25_w2": 0.4, "iwm_fri2_d25_w2": 0.5}
        st = ((0.0, time(13, 44)), (0.5, time(13, 59)))

        class X(W.WeekdaySpreads):
            VARIANTS = {"S": W.Tier(iwm, entry=(0.5, False), fill=False, entry_steps=st),
                        "N": W.Tier(iwm, entry=(0.5, False), fill=False)}
        s, n = X("S"), X("N")
        d = date(2025, 11, 21)
        self.assertIn(time(13, 45), s.times(d))
        self.assertNotIn(time(13, 45), n.times(d))
        self.assertIn(time(13, 45), s.needs()["IWM"].minutes)
        self.assertEqual(n.needs()["IWM"].minutes, (W.ENTRY["IWM"], W.ENTRY["SPY"]))     # 不设的档不变

    def test_check_steps(self):
        from datetime import time
        iwm = {"iwm_fri2_d25_w2": 0.5}
        st = ((0.0, time(13, 44)), (0.5, time(13, 59)))
        W.check_steps(W.Tier(iwm, entry=(0.5, False), fill=False, entry_steps=st))
        W.check_steps(W.Tier(iwm))                                                # 不设不查
        for t in (W.Tier(iwm, fill=False, entry_steps=st),                        # 要限价开仓
                  W.Tier(iwm, entry=(0.5, True), fill=False, entry_steps=st),     # 不能和补单同用
                  W.Tier(iwm, entry=(0.5, False), fill=False, cal=True, entry_steps=st),
                  W.Tier({"spy_fri2_d15_w2": 0.5}, entry=(0.5, False), fill=False, entry_steps=st),
                  W.Tier(iwm, entry=(0.5, False), fill=False, entry_steps=((0.0, time(13, 50)), (0.5, time(13, 45))))):
            with self.assertRaises(ValueError):
                W.check_steps(t)


class RvGate(unittest.TestCase):
    # #97 记录 14：Tier.rv_gate，周五开的流用 IWM 截至前一交易日的 n 日已实现波动代替现行门槛（VIX、VIX / VIX3M、FOMC）
    def test_rv_n(self):
        rng = np.random.default_rng(0)
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 80)))
        d = [date(2025, 1, 1)] * 80
        self.assertAlmostEqual(W.rv_n(d, c, 20), W.rv20(d, c))                      # n = 20 与 rv20 相同
        x = np.diff(np.log(c[-61:]))
        self.assertAlmostEqual(W.rv_n(d, c, 60), float(np.sqrt(np.var(x, ddof=1) * 252)))
        self.assertIsNone(W.rv_n(d[:30], c[:30], 60))                               # 日线不够 n + 1 个收盘

    def test_rv_gate_ok(self):
        fri, fri1, mon = (W.STREAMS[n] for n in ("iwm_fri2_d25_w2", "iwm_fri1_d25_w2", "iwm_mon1_d25_w2"))
        t = W.Tier({"iwm_fri2_d25_w2": 0.5}, rv_gate=(20, 0.28))
        self.assertTrue(W.rv_gate_ok(fri, t, 0.25))
        self.assertFalse(W.rv_gate_ok(fri, t, 0.28))                                # 达到阈值就不开
        self.assertFalse(W.rv_gate_ok(fri1, t, None))                               # 算不出不开
        self.assertTrue(W.rv_gate_ok(fri1, t, 0.10))                                # 替身流也是周五开
        self.assertIsNone(W.rv_gate_ok(mon, t, 0.50))                               # 周一流照查现行门槛
        self.assertIsNone(W.rv_gate_ok(fri, W.Tier({"iwm_fri2_d25_w2": 0.5}), 0.50))   # 不设的档照旧


if __name__ == "__main__":
    unittest.main()
