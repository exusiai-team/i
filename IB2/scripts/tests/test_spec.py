"""口径常量：窗口首尾相接（IB2/AGENTS.md 四）。"""
import unittest
from datetime import timedelta

from scripts import spec


class Windows(unittest.TestCase):
    def test_is_oos_contiguous(self):
        self.assertEqual(spec.WINDOWS["IS"][0], spec.S0)
        self.assertEqual(spec.WINDOWS["IS"][1] + timedelta(days=1), spec.WINDOWS["OOS"][0])
        self.assertEqual(spec.WINDOWS["FULL"], (spec.S0, spec.DATA_END))
        self.assertEqual(spec.DATA_END, spec.WINDOWS["OOS"][1])


if __name__ == "__main__":
    unittest.main()
