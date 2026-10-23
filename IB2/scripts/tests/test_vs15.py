"""strategy/vs15.py 的参数关系：删流、按比例分额度。机制的单测在 test_weekday.py。"""
import unittest

from scripts.plugin import weekday as W
from strategy import vs15


class Variants(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
