"""strategy/iwmw.py 的参数关系：替身流变体。机制的单测在 test_weekday.py。"""
import unittest
from dataclasses import replace

from scripts.plugin import weekday as W
from strategy import iwmw


class AltOnly(unittest.TestCase):
    def test_fri1_variants(self):
        # #115：全程只开周五 → 周一（iwm_fri1_d25_w2），用 iwm_fri2 的比例；其余与母档相同
        for new, base in (("IWMWG60F1", "IWMWG60"), ("IWMWF1", "IWMW")):
            a, b = iwmw.VARIANTS[new], iwmw.VARIANTS[base]
            self.assertEqual(a.weights, {"iwm_fri1_d25_w2": b.weights["iwm_fri2_d25_w2"]})
            self.assertEqual(replace(a, weights=b.weights), b)
            self.assertEqual(set(iwmw.IWMW(new).needs()), {"IWM"})

    def test_fri2_only(self):
        # F2 = IWMWG60 只留周五 → 周二（iwm_fri2_d25_w2），不开周一 → 周二；比例与其余设定照母档
        a, b = iwmw.VARIANTS["IWMWG60F2"], iwmw.VARIANTS["IWMWG60"]
        self.assertEqual(a.weights, {"iwm_fri2_d25_w2": b.weights["iwm_fri2_d25_w2"]})
        self.assertEqual(replace(a, weights=b.weights), b)
        self.assertEqual(set(iwmw.IWMW("IWMWG60F2").needs()), {"IWM"})

    def test_alt_before_listing(self):
        # #115：FB = IWMWG60 + 挂牌前替身流（Tier.alt），其余相同
        a, b = iwmw.VARIANTS["IWMWG60FB"], iwmw.VARIANTS["IWMWG60"]
        self.assertEqual(a.alt, {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"})
        self.assertEqual(replace(a, alt=None), b)

    def test_fri3_variants(self):
        # #115 记录 3：周五 → 周三（周三到期 2021-10-13 起），F3 持有到期，F3H 开仓后满 2 个交易日（周二）收盘平
        s = W.STREAMS["iwm_fri3_d25_w2"]
        self.assertEqual((s.sym, s.weekday, s.h, s.delta, s.width), ("IWM", 4, 3, 0.25, 0.02))
        b = iwmw.VARIANTS["IWMWG60"]
        for new, hold in (("IWMWG60F3", None), ("IWMWG60F3H", 2)):
            a = iwmw.VARIANTS[new]
            self.assertEqual(a.weights, {"iwm_fri3_d25_w2": b.weights["iwm_fri2_d25_w2"]})
            self.assertEqual(a.hold, hold)
            self.assertEqual(replace(a, weights=b.weights, hold=None), b)
            self.assertEqual(set(iwmw.IWMW(new).needs()), {"IWM"})


if __name__ == "__main__":
    unittest.main()
