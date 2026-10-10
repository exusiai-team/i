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


if __name__ == "__main__":
    unittest.main()
