"""strategy/iwmw.py 的参数关系：替身流变体。机制的单测在 test_weekday.py。"""
import unittest
from dataclasses import replace

from strategy import iwmw


class AltOnly(unittest.TestCase):
    def test_fri1_variants(self):
        # #115：全程只开周五 → 周一（iwm_fri1_d25_w2），用 iwm_fri2 的比例；其余与母档相同
        for new, base in (("IWMWG60F1", "IWMWG60"), ("IWMWF1", "IWMW")):
            a, b = iwmw.VARIANTS[new], iwmw.VARIANTS[base]
            self.assertEqual(a.weights, {"iwm_fri1_d25_w2": b.weights["iwm_fri2_d25_w2"]})
            self.assertEqual(replace(a, weights=b.weights), b)
            self.assertEqual(set(iwmw.IWMW(new).needs()), {"IWM"})


if __name__ == "__main__":
    unittest.main()
