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

    def test_cap_table(self):
        caps = W.cap_table(0.50, ((0.03, 0.03), (0.12, 0.10), (0.20, 0.01)))
        np.testing.assert_allclose(caps, (0.25, 0.5, 0.5))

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

    def test_tier_stop_override(self):
        s = W.STREAMS["iwm_fri2_d25_w2"]
        self.assertEqual(W.stream_stop(s, W.Tier({})), 2.0)            # 默认用流自己的停损
        self.assertIsNone(W.stream_stop(s, W.Tier({}, stop=None)))      # 不设停损
        self.assertEqual(W.stream_stop(s, W.Tier({}, stop=3.0)), 3.0)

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

    def test_normal_gap(self):
        self.assertEqual(W.normal_gap(4, 1), 3)
        self.assertEqual(W.normal_gap(4, 2), 4)
        self.assertEqual(W.normal_gap(3, 6), 8)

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
        self.assertEqual(W.entry_at(W.STREAMS["qqq_fri2_d25_w2"]), time(15, 50))     # QQQ 只有 15:00–16:00 的分钟报价
        self.assertEqual(W.entry_at(W.STREAMS["soxl_fri5_d25_w2"]), time(13, 30))
        self.assertEqual(W.entry_at(W.STREAMS["gld_fri1_d25_w2"]), spec.MARKET_CLOSE)  # 只有 EOD：收盘开
        self.assertEqual(W.LIMIT_TILL["QQQ"], time(15, 59))
        self.assertEqual(W.LIMIT_TILL["SOXL"], time(13, 59))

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
        self.assertFalse(W.iwm_only(W.Tier({"spy_fri2_d15_w2": 0.5}, fill=False)))

    def test_splits(self):
        from scripts.engine.market import SPLITS
        self.assertEqual(SPLITS["SOXX"], ((date(2024, 3, 7), 3),))
        self.assertEqual(SPLITS["XLE"], ((date(2025, 12, 5), 2),))
        # 2020-01 起对富途不复权 1 分钟线逐个核出的拆股（yf_daily 里全部按拆股调整过）
        self.assertEqual(SPLITS["NVDA"], ((date(2021, 7, 20), 4), (date(2024, 6, 10), 10)))
        self.assertEqual(SPLITS["TSLA"], ((date(2020, 8, 31), 5), (date(2022, 8, 25), 3)))
        self.assertEqual(SPLITS["SMH"], ((date(2023, 5, 5), 2),))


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
