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

    def test_limit_entry_robustness_variants(self):
        # #41 记录 38：同样的限价开仓（k = 0.5、不追）套到 VS1 与 V 系，其余参数同原档
        from strategy import v
        for new, base, mod in (("VS1M5", "VS1", vs15.VS15), ("V15M5", "V15", v.V), ("V1M5", "V1", v.V), ("V2M5", "V2", v.V)):
            a, b = mod(new).tier, mod(base).tier
            self.assertEqual(a.entry, (0.5, False))
            self.assertIsNone(b.entry)
            self.assertEqual((a.weights, a.cap_c, a.vol), (b.weights, b.cap_c, b.vol))


if __name__ == "__main__":
    unittest.main()
