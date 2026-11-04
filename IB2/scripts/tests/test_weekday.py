"""scripts/plugin/weekday.py 的机制：选腿、尾部预算定仓、平静时放宽上限、止盈止损、到期买回、门槛、交易日推算；
以及各档参数文件（strategy/ 下继承 WeekdaySpreads 的）都能构造、流都在 STREAMS 里。盘口是手写的小链，只检验规则。"""
import unittest
from dataclasses import replace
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


def greeks(ch, T=3 / 365, df=1.0):
    """链 → put_greeks（同 WeekdaySpreads._greeks 取到期 E 的 numpy 列）。"""
    c = ch.filter(pl.col("expiration") == E)
    return W.put_greeks(c["strike"].to_numpy(), (c["right"] == "C").to_numpy(), c["bid"].to_numpy(), c["ask"].to_numpy(), T, df)


class Select(unittest.TestCase):
    def test_short_by_delta_long_below_width(self):
        g = greeks(chain())
        self.assertAlmostEqual(g[4], 200.0, delta=0.05)
        self.assertEqual(W.pick_strikes(g, delta=0.25, width=0.02), (198.0, 194.0))   # 3 天 20% 波动下 198P 的 Δ 最接近 −0.25；198 − 2% × 200 = 194
        s, l = W.legs_of("IWM", E, 198.0, 194.0)
        self.assertEqual((s.ratio, l.ratio), (-1, +1))

    def test_no_lower_strike_returns_none(self):
        self.assertIsNone(W.pick_strikes(greeks(chain(ks=(198.0, 200.0, 202.0))), 0.25, 0.20))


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

    def test_spy_uses_spy_drop(self):
        # SPY 用情景里 SPY 的跌幅，IWM / RUTW 用 IWM 的跌幅
        x = (Leg(OptionContract("SPY", E, 200.0, "P"), -1), Leg(OptionContract("SPY", E, 196.0, "P"), +1))
        m = (Leg(OptionContract("RUTW", E, 200.0, "P"), -1), Leg(OptionContract("RUTW", E, 196.0, "P"), +1))
        spots = {"IWM": 200.0, "SPY": 200.0, "RUTW": 200.0}
        # IWM 跌 0、SPY 跌 3%：SPY 每组亏 400 → 上限 2500 / 400 = 6；RUTW 不亏 → 不受限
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

    def test_stop_hit(self):
        # 收 0.33：2 倍权利金 → 成本 ≥ 0.99 触发
        self.assertTrue(W.stop_hit(0.33, 1.15, 2.0))
        self.assertFalse(W.stop_hit(0.33, 0.98, 2.0))
        self.assertFalse(W.stop_hit(0.33, 9.0, None))
        self.assertFalse(W.Tier({}).stop_mid)

    def test_entry_limit_price(self):
        # 卖 200P（1.00 / 1.10）买 196P（0.40 / 0.46）：对手价 −1.00 + 0.46 = −0.54，中间价 −1.05 + 0.43 = −0.62
        b, a = np.array([1.00, 0.40]), np.array([1.10, 0.46])
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 0.0), -0.62)
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 0.5), -0.58)
        self.assertAlmostEqual(W.entry_limit(SPREAD, b, a, 1.0), -0.54)
        # 半分钱向少收的方向取整：中间价 −0.625 → −0.62
        self.assertAlmostEqual(W.entry_limit(SPREAD, np.array([1.00, 0.40]), np.array([1.11, 0.46]), 0.0), -0.62)
        self.assertIsNone(W.entry_limit(SPREAD, np.array([np.nan, 0.40]), a, 0.0))

    def test_buyback_band(self):
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=199.0))
        self.assertTrue(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.4))      # 短腿上方 0.25% 内
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=200.6))
        self.assertFalse(W.needs_buyback(Ks=200.0, Kl=196.0, F=195.0))     # 两腿都价内：任其交割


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


class Tiers(unittest.TestCase):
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


class CrossAsset(unittest.TestCase):
    """#97：IWMW 搬到其它标的——各标的的开仓时刻、按波动倍数放大的尾部情景、按标的的挂牌日、持有 N 个交易日后收盘平。"""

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
        self.assertFalse(W.iwm_only(W.Tier({"spy_fri2_d15_w2": 0.5}, fill=False)))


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


class RunGate(unittest.TestCase):
    # #121 第10轮：Tier.run_gate，IWM 前 n 日涨幅按 20 日 σ 标准化后超过阈值，那几个星期几开的流不开
    def test_run_z(self):
        rng = np.random.default_rng(1)
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 40)))
        d = [date(2025, 1, 1)] * 40
        x = np.diff(np.log(c[-21:]))
        want = np.log(c[-1] / c[-6]) / (np.std(x, ddof=1) * np.sqrt(5))
        self.assertAlmostEqual(W.run_z(d, c, 5), float(want))
        self.assertIsNone(W.run_z(d[:20], c[:20], 5))                               # 不够 21 个收盘算 20 日 σ
        c2 = c.copy()
        c2[:30] *= 2                                                                # 2:1 拆股：拆股前的成交价是现在的 2 倍
        self.assertAlmostEqual(W.run_z(d[:30] + [date(2025, 2, 1)] * 10, c2, 5, ((date(2025, 2, 1), 2.0),)), float(want))

    def test_run_gate_ok(self):
        fri, mon = (W.STREAMS[n] for n in ("iwm_fri2_d25_w2", "iwm_mon1_d25_w2"))
        t = W.Tier({"iwm_fri2_d25_w2": 0.5}, run_gate=(5, 1.0, (4, 0)))
        self.assertTrue(W.run_gate_ok(fri, t, 0.99))
        self.assertFalse(W.run_gate_ok(fri, t, 1.01))                               # 涨超 1σ 不开
        self.assertFalse(W.run_gate_ok(mon, t, 1.5))                                # 列出的星期几都查
        self.assertTrue(W.run_gate_ok(fri, t, None))                                # 算不出照开
        self.assertTrue(W.run_gate_ok(mon, replace(t, run_gate=(5, 1.0, (4,))), 3.0))   # 没列的星期几不查
        self.assertTrue(W.run_gate_ok(fri, W.Tier({"iwm_fri2_d25_w2": 0.5}), 9.0))     # 不设的档照旧


class PhaseCaps(unittest.TestCase):
    # #121：Tier.cap_phase = (τ, 高且回落倍数, 低且回落倍数)：按 RV20 高低 × 波动在扩张（RV5 > RV20）还是回落定倍数，扩张不动
    def test_phase_caps(self):
        t = W.Tier({}, 0.5, cap_phase=(0.2, 1.5, 0.5))
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.25, 0.20), (0.3, 0.6))    # 高且回落：放宽
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.15, 0.10), (0.1, 0.2))    # 低且回落：收紧
        self.assertEqual(W.phase_caps((0.2, 0.4), t, 0.25, 0.30), (0.2, 0.4))              # 扩张：不动
        self.assertEqual(W.phase_caps((0.2, 0.4), t, 0.15, 0.16), (0.2, 0.4))
        self.assertEqual(W.phase_caps((0.2, 0.4), t, None, 0.1), (0.2, 0.4))               # 算不出照原样
        self.assertEqual(W.phase_caps((0.2, 0.4), W.Tier({}, 0.5), 0.25, 0.2), (0.2, 0.4))

    # Tier.cap_phase_days：只在这些星期几的上限上乘倍数（第 6 轮：只放大周五流），其余星期原样；None = 每天都乘
    def test_phase_days(self):
        t = W.Tier({}, 0.5, cap_phase=(0.2, 1.5, 0.5), cap_phase_days=(4,))
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.25, 0.20, 4), (0.3, 0.6))     # 周五：乘
        self.assertEqual(W.phase_caps((0.2, 0.4), t, 0.25, 0.20, 0), (0.2, 0.4))               # 周一：不动
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), W.Tier({}, 0.5, cap_phase=(0.2, 1.5, 0.5)), 0.25, 0.20, 0), (0.3, 0.6))

    # Tier.phase_ref = n：高低按 RV20 ≥ τ × RVn 分（τ 成了比值），不用绝对阈值；ref 由调用方传入 RVn
    def test_phase_ref(self):
        t = W.Tier({}, 0.5, cap_phase=(1.0, 1.5, 0.5), phase_ref=60)
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.15, 0.10, 4, ref=0.12), (0.3, 0.6))   # RV20 高于 RV60：放宽
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.15, 0.10, 4, ref=0.20), (0.1, 0.2))   # 低于：收紧
        self.assertEqual(W.phase_caps((0.2, 0.4), t, 0.15, 0.10, 4, ref=None), (0.2, 0.4))             # 算不出照原样
        self.assertEqual(W.calm_delta_of(replace(t, calm_delta=(0.2, (4,))), 0.15, 0.10, 4, ref=0.20), 0.2)

    # Tier.calm_delta = (Δ, 星期几)：低且回落的那些星期几改用 Δ 选短腿，上限不再乘低且回落倍数；别的阶段、别的星期照旧
    def test_calm_delta(self):
        t = W.Tier({}, 0.5, cap_phase=(0.2, 1.5, 0.5), calm_delta=(0.20, (4,)))
        self.assertEqual(W.calm_delta_of(t, 0.15, 0.10, 4), 0.20)                          # 周五低且回落：换 Δ
        self.assertEqual(W.phase_caps((0.2, 0.4), t, 0.15, 0.10, 4), (0.2, 0.4))           # 且不减半
        self.assertIsNone(W.calm_delta_of(t, 0.15, 0.10, 0))                               # 周一照旧减半
        np.testing.assert_allclose(W.phase_caps((0.2, 0.4), t, 0.15, 0.10, 0), (0.1, 0.2))
        self.assertIsNone(W.calm_delta_of(t, 0.25, 0.20, 4))                               # 高且回落、扩张、算不出：不换
        self.assertIsNone(W.calm_delta_of(t, 0.15, 0.16, 4))
        self.assertIsNone(W.calm_delta_of(t, None, 0.10, 4))
        self.assertIsNone(W.calm_delta_of(W.Tier({}, 0.5, cap_phase=(0.2, 1.5, 0.5)), 0.15, 0.10, 4))


if __name__ == "__main__":
    unittest.main()
