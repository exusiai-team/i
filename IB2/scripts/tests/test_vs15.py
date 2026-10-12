"""strategy/vs15.py 的参数：六条流的额度顺序、× 1.5 档的比例、尾部上限、按波动定仓。机制的单测在 test_weekday.py。"""
import unittest

from scripts.plugin import weekday as W
from strategy import vs15


class Variants(unittest.TestCase):
    def test_weights_and_caps(self):
        st = vs15.VS15("VS15")
        self.assertEqual(list(st.tier.weights), ["spy_fri5_d20_w8", "iwm_mon1_d25_w8", "iwm_mon2_d10_w8",
                                                 "spy_thu6_d40_w16", "iwm_fri2_d25_w2", "spy_fri2_d15_w2"])
        self.assertAlmostEqual(st.tier.weights["iwm_fri2_d25_w2"], 0.39)
        self.assertAlmostEqual(vs15.VS15("VS1").tier.weights["iwm_fri2_d25_w2"], 0.26)
        self.assertEqual(st.caps, dict.fromkeys((0, 3, 4), W.cap_table(0.50)))      # 周一、周四、周五查
        self.assertEqual(vs15.VS15("VS1").caps[4], W.cap_table(0.35))
        self.assertEqual(st.tier.vol, (0.1763, 0.5, 1.5))
        self.assertEqual(vs15.VS15().name, "VS15")           # 第一个是默认
        self.assertIsNone(st.tier.entry)                     # 现行档市价开仓

    def test_limit_entry_variants(self):
        # #41 记录 36：VS15 换成限价开仓，k = 0 / 0.5 × 追 / 不追，其余参数与 VS15 相同
        base = vs15.VS15("VS15").tier
        for name, entry in (("VS15M0", (0.0, False)), ("VS15M0C", (0.0, True)), ("VS15M5", (0.5, False)),
                            ("VS15M5C", (0.5, True))):
            t = vs15.VS15(name).tier
            self.assertEqual(t.entry, entry)
            self.assertEqual((t.weights, t.cap_c, t.vol), (base.weights, base.cap_c, base.vol))
        self.assertIn(W.CHASE_AT["IWM"], vs15.VS15("VS15M0C").times(None))
        self.assertNotIn(W.CHASE_AT["IWM"], vs15.VS15("VS15").times(None))

    def test_limit_entry_confirmation_variants(self):
        base = vs15.VS15("VS15M5").tier
        for name, confirm in (("VS15M5P1", (1, 1)), ("VS15M5H2", (0, 2))):
            t = vs15.VS15(name).tier
            self.assertEqual(t.entry, (0.5, False))
            self.assertEqual(t.entry_confirm, confirm)
            self.assertEqual((t.weights, t.cap_c, t.vol), (base.weights, base.cap_c, base.vol))


    def test_limit_entry_robustness_variants(self):
        # #41 记录 38：同样的限价开仓（k = 0.5、不追）套到 VS1 与 V 系，其余参数同原档
        from strategy import v
        for new, base, mod in (("VS1M5", "VS1", vs15.VS15), ("V15M5", "V15", v.V), ("V1M5", "V1", v.V), ("V2M5", "V2", v.V)):
            a, b = mod(new).tier, mod(base).tier
            self.assertEqual(a.entry, (0.5, False))
            self.assertIsNone(b.entry)
            self.assertEqual((a.weights, a.cap_c, a.vol), (b.weights, b.cap_c, b.vol))

    def test_drop_spy_thu_variants(self):
        # #41 记录 40：删 spy_thu6_d40_w16；R = 额度按比例分给其余五条流（总额度不变，单流上限 1）
        thu = "spy_thu6_d40_w16"
        for new, base in (("VS15X", "VS15"), ("VS15XR", "VS15"), ("VS15M5X", "VS15M5"), ("VS15M5XR", "VS15M5")):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertNotIn(thu, a.weights)
            self.assertEqual(list(a.weights), [n for n in b.weights if n != thu])
            self.assertEqual((a.cap_c, a.vol, a.entry), (b.cap_c, b.vol, b.entry))
            rest = {n: w for n, w in b.weights.items() if n != thu}
            if new.endswith("R"):
                k = sum(b.weights.values()) / sum(rest.values())
                self.assertEqual(a.weights, W.scale(rest, k))
                self.assertAlmostEqual(sum(a.weights.values()), sum(b.weights.values()), delta=0.001)
            else:
                self.assertEqual(a.weights, rest)

    def test_stop_variants(self):
        # #41 记录 42：收盘停损 NS = 不设、S3 = 3 倍权利金；其余同原档
        for new, base, stop in (("VS15NS", "VS15", None), ("VS15S3", "VS15", 3.0),
                                ("VS15M5NS", "VS15M5", None), ("VS15M5S3", "VS15M5", 3.0)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual(a.stop, stop)
            self.assertEqual(b.stop, W.STREAM_STOP)
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry), (b.weights, b.cap_c, b.vol, b.entry))

    def test_stop3_combo_and_robustness(self):
        # #41 记录 44：M5X / M5XR 叠加停损 3 倍；停损 3 倍套到 VS1M5 / V15M5
        from strategy import v
        for new, base, mod in (("VS15M5XS3", "VS15M5X", vs15.VS15), ("VS15M5XRS3", "VS15M5XR", vs15.VS15),
                               ("VS1M5S3", "VS1M5", vs15.VS15), ("V15M5S3", "V15M5", v.V)):
            a, b = mod(new).tier, mod(base).tier
            self.assertEqual(a.stop, 3.0)
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry), (b.weights, b.cap_c, b.vol, b.entry))

    def test_stop_basis_variants(self):
        # #41 记录 46：停损按最大亏损的 50% / 75%，或 2 倍权利金但用中间价判断
        b = vs15.VS15("VS15M5").tier
        for new, stop, basis, mid in (("VS15M5W50", 0.5, "maxloss", False), ("VS15M5W75", 0.75, "maxloss", False),
                                      ("VS15M5MID", W.STREAM_STOP, "credit", True)):
            a = vs15.VS15(new).tier
            self.assertEqual((a.stop, a.stop_basis, a.stop_mid), (stop, basis, mid))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry), (b.weights, b.cap_c, b.vol, b.entry))

    def test_mid_stop_robustness(self):
        # #41 记录 48：中间价触发 × 3 倍；中间价触发套到 VS1M5 / VS15
        for new, base, stop in (("VS15M5MIDS3", "VS15M5", 3.0), ("VS1M5MID", "VS1M5", W.STREAM_STOP), ("VS15MID", "VS15", W.STREAM_STOP)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.stop, a.stop_basis, a.stop_mid), (stop, "credit", True))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry), (b.weights, b.cap_c, b.vol, b.entry))

    def test_fri2_width_variants(self):
        # #41 记录 50：iwm_fri2 宽 2% 换成宽 3% / 4%（同 Δ、同比例、同位置）
        for new, base, w in (("VS15F3", "VS15", 3), ("VS15F4", "VS15", 4), ("VS15M5F3", "VS15M5", 3), ("VS15M5F4", "VS15M5", 4)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            n = f"iwm_fri2_d25_w{w}"
            self.assertEqual(list(a.weights), [n if k == "iwm_fri2_d25_w2" else k for k in b.weights])
            self.assertEqual(a.weights[n], b.weights["iwm_fri2_d25_w2"])
            self.assertEqual(W.STREAMS[n], W.Stream(n, "IWM", 4, 2, 0.25, w / 100, None, 2.0))
            self.assertEqual((a.cap_c, a.vol, a.entry, a.stop), (b.cap_c, b.vol, b.entry, b.stop))

    def test_limit_till_variants(self):
        # #41 记录 52：IWM 限价单挂到 15:00
        from datetime import time
        for new, base in (("VS15M5T15", "VS15M5"), ("VS1M5T15", "VS1M5")):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.entry_till, b.entry_till), (time(15, 0), None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop), (b.weights, b.cap_c, b.vol, b.entry, b.stop))


    def test_index_variants(self):
        # #41 记录 54：IWM 流换 MRUT、SPY 流换 XSP（拆解：只换一边），其余同原档
        for new, base, ix in (("VS15IX", "VS15", {"IWM": "MRUT", "SPY": "XSP"}), ("VS15MIDIX", "VS15MID", {"IWM": "MRUT", "SPY": "XSP"}),
                              ("VS15IXR", "VS15", {"IWM": "MRUT"}), ("VS15IXS", "VS15", {"SPY": "XSP"})):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.index, b.index), (ix, None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop, a.stop_mid),
                             (b.weights, b.cap_c, b.vol, b.entry, b.stop, b.stop_mid))

    def test_thin_premium_variants(self):
        # #41 记录 58：权利金厚度的动态门槛，其余参数不变
        for new, base, q in (("VS15PT", "VS15", 1 / 3), ("VS15MIDPT", "VS15MID", 1 / 3), ("VS15PT25", "VS15", 1 / 4)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.thin, b.thin), ((q, 20), None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop, a.stop_mid),
                             (b.weights, b.cap_c, b.vol, b.entry, b.stop, b.stop_mid))
    def test_reserve_variants(self):
        # #41 记录 60：周四的单先替周五 iwm_fri2 预留尾部预算，其余参数不变
        for new, base, f in (("VS15RF", "VS15", 1.0), ("VS15MIDRF", "VS15MID", 1.0), ("VS15RF50", "VS15", 0.5)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.reserve, b.reserve), (("iwm_fri2_d25_w2", f), None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop, a.stop_mid, a.thin),
                             (b.weights, b.cap_c, b.vol, b.entry, b.stop, b.stop_mid, b.thin))
    def test_expiry_day_stop_variants(self):
        # #41 记录 63：到期日盘中条件单，其余参数不变
        for new, base, x in (("VS15XE", "VS15", "stream"), ("VS15MIDXE", "VS15MID", "stream"), ("VS15XE3", "VS15", 3.0)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.xstop, b.xstop), (x, None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop, a.stop_mid, a.thin, a.reserve),
                             (b.weights, b.cap_c, b.vol, b.entry, b.stop, b.stop_mid, b.thin, b.reserve))

    def test_expiry_split_variants(self):
        # #41 记录 66：iwm_fri2 的比例按 frac 分给同参数的周五 → 周三（iwm_fri3），紧接在 iwm_fri2 之后，总比例不变，其余参数不变
        for new, base, f in (("VS15W50", "VS15", 0.5), ("VS15MIDW50", "VS15MID", 0.5), ("VS15W33", "VS15", 1 / 3),
                             ("VS15W100", "VS15", 1.0)):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            w = b.weights["iwm_fri2_d25_w2"]
            self.assertAlmostEqual(a.weights["iwm_fri3_d25_w2"], round(f * w, 4))
            self.assertAlmostEqual(a.weights.get("iwm_fri2_d25_w2", 0.0), w - round(f * w, 4))
            self.assertAlmostEqual(sum(a.weights.values()), sum(b.weights.values()))
            names = [n for n in a.weights if n != "iwm_fri3_d25_w2"]
            self.assertEqual(names, [n for n in b.weights if f < 1 or n != "iwm_fri2_d25_w2"])
            order = list(a.weights)
            self.assertEqual(order.index("iwm_fri3_d25_w2"), list(b.weights).index("iwm_fri2_d25_w2") + (f < 1))
            self.assertEqual((a.cap_c, a.vol, a.entry, a.stop, a.stop_mid, a.thin, a.reserve, a.xstop),
                             (b.cap_c, b.vol, b.entry, b.stop, b.stop_mid, b.thin, b.reserve, b.xstop))

    def test_monday_morning_entry_variants(self):
        # #41 记录 73：周一的两条 IWM 流改在上午开，其余参数不变；F2AM = iwm_fri2 换成同 Δ、同宽、同比例的周一上午 → 周二
        from datetime import time
        mon = ("iwm_mon1_d25_w8", "iwm_mon2_d10_w8")
        for new, base, at in (("VS15AM", "VS15", time(9, 45)), ("VS15MIDAM", "VS15MID", time(9, 45)),
                              ("VS15AM1030", "VS15", time(10, 30))):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual((a.at, b.at), (dict.fromkeys(mon, at), None))
            self.assertEqual((a.weights, a.cap_c, a.vol, a.entry, a.stop, a.stop_mid, a.thin, a.reserve, a.xstop),
                             (b.weights, b.cap_c, b.vol, b.entry, b.stop, b.stop_mid, b.thin, b.reserve, b.xstop))
        a, b = vs15.VS15("VS15F2AM").tier, vs15.VS15("VS15").tier
        self.assertEqual(list(a.weights), [("iwm_mon1_d25_w2" if n == "iwm_fri2_d25_w2" else n) for n in b.weights])
        self.assertEqual(a.weights["iwm_mon1_d25_w2"], b.weights["iwm_fri2_d25_w2"])
        self.assertEqual(a.at, {"iwm_mon1_d25_w2": time(9, 45)})
        self.assertEqual(W.STREAMS["iwm_mon1_d25_w2"], W.Stream("iwm_mon1_d25_w2", "IWM", 0, 1, 0.25, 0.02, None, 2.0))

    def test_monday_narrow_variants(self):
        # #41 记录 76：周一两条 IWM 流只改宽度（同 Δ、同比例、同位置）；M1W2 只改 iwm_mon1
        swap = {"MW2": {"iwm_mon1_d25_w8": "iwm_mon1_d25_w2", "iwm_mon2_d10_w8": "iwm_mon2_d10_w2"},
                "MW4": {"iwm_mon1_d25_w8": "iwm_mon1_d25_w4", "iwm_mon2_d10_w8": "iwm_mon2_d10_w4"},
                "M1W2": {"iwm_mon1_d25_w8": "iwm_mon1_d25_w2"}}
        for new, base, k in (("VS15MW2", "VS15", "MW2"), ("VS15MIDMW2", "VS15MID", "MW2"), ("VS15MW4", "VS15", "MW4"),
                             ("VS15M1W2", "VS15", "M1W2")):
            a, b = vs15.VS15(new).tier, vs15.VS15(base).tier
            self.assertEqual(list(a.weights), [swap[k].get(n, n) for n in b.weights])
            self.assertEqual(list(a.weights.values()), list(b.weights.values()))
            self.assertEqual((a.cap_c, a.vol, a.entry, a.stop, a.stop_mid, a.thin, a.reserve, a.xstop, a.at),
                             (b.cap_c, b.vol, b.entry, b.stop, b.stop_mid, b.thin, b.reserve, b.xstop, b.at))
            for old, n in swap[k].items():
                s, o = W.STREAMS[n], W.STREAMS[old]
                self.assertEqual((s.sym, s.weekday, s.h, s.delta, s.tp, s.stop), (o.sym, o.weekday, o.h, o.delta, o.tp, o.stop))
                self.assertAlmostEqual(s.width, int(n[-1]) / 100)


if __name__ == "__main__":
    unittest.main()
