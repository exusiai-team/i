"""口径常量：窗口首尾相接、折都落在 IS 内（IB2/AGENTS.md 四）。"""
import unittest
from datetime import timedelta

from scripts import spec


class Windows(unittest.TestCase):
    def test_is_oos_contiguous(self):
        self.assertEqual(spec.WINDOWS["IS"][0], spec.S0)
        self.assertEqual(spec.WINDOWS["IS"][1] + timedelta(days=1), spec.WINDOWS["OOS"][0])
        self.assertEqual(spec.WINDOWS["FULL"], (spec.S0, spec.DATA_END))
        self.assertEqual(spec.DATA_END, spec.WINDOWS["OOS"][1])

    def test_folds_train_from_s0_and_test_after_train(self):
        for name, ((a, b), (c, d)) in spec.FOLDS.items():
            self.assertEqual(a, spec.S0, name)
            self.assertEqual(b + timedelta(days=1), c, name)
            self.assertLess(c, d, name)
            self.assertLessEqual(d, spec.IS_END, name)

    def test_fold_tests_tile_is_tail(self):
        tests = sorted(t for _, t in spec.FOLDS.values())
        for (_, z), (a, _) in zip(tests, tests[1:]):
            self.assertEqual(z + timedelta(days=1), a)
        self.assertEqual(tests[-1][1], spec.IS_END)


class Costs(unittest.TestCase):
    def test_fee_and_multiplier(self):
        self.assertEqual(spec.FEE_PER_CONTRACT, 0.65)
        self.assertEqual(spec.MULTIPLIER, 100)
        self.assertEqual(spec.EXERCISE_FEE, 0.0)

    def test_capitals(self):
        self.assertEqual((spec.CAPITAL, spec.CAPITAL_BIG), (25_000, 1_000_000))


if __name__ == "__main__":
    unittest.main()
