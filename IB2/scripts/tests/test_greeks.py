"""策略工具：Black-76 价格、二分反解 IV、put Δ、平价远期。"""
import unittest

import numpy as np

from scripts.strategies.greeks import black76, implied_vol, parity_forward, put_delta


class B76(unittest.TestCase):
    def test_put_call_parity_of_model(self):
        c = black76(100.0, 95.0, 0.1, 0.2, True)
        p = black76(100.0, 95.0, 0.1, 0.2, False)
        self.assertAlmostEqual(c - p, 5.0)

    def test_iv_roundtrip(self):
        K = np.array([90.0, 95.0, 100.0])
        px = black76(100.0, K, 0.05, 0.25, False)
        iv = implied_vol(px, 100.0, K, 0.05, False)
        np.testing.assert_allclose(iv, 0.25, atol=1e-6)

    def test_iv_below_intrinsic_is_nan(self):
        self.assertTrue(np.isnan(implied_vol(np.array([4.0]), 100.0, np.array([105.0]), 0.05, False))[0])

    def test_put_delta(self):
        d = put_delta(100.0, np.array([80.0, 100.0, 120.0]), 0.1, np.array([0.2, 0.2, 0.2]))
        self.assertTrue(-0.05 < d[0] < 0)
        self.assertAlmostEqual(d[1], -0.4874, places=3)
        self.assertTrue(d[2] < -0.95)


class Parity(unittest.TestCase):
    def test_median_of_five_nearest(self):
        F, df = 100.0, 0.999
        K = np.arange(90.0, 111.0)
        c = np.array([black76(F, k, 0.05, 0.2, True) for k in K]) * df
        p = np.array([black76(F, k, 0.05, 0.2, False) for k in K]) * df
        self.assertAlmostEqual(parity_forward(K, c, p, df), F, places=9)

    def test_needs_pairs(self):
        self.assertTrue(np.isnan(parity_forward(np.array([]), np.array([]), np.array([]), 1.0)))


if __name__ == "__main__":
    unittest.main()
