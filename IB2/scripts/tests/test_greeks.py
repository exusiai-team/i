"""策略工具：Black-76 价格、二分反解 IV、put Δ、平价远期。"""
import unittest

import numpy as np

from scripts.plugin.greeks import black76, implied_vol, parity_forward, put_delta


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

    def test_scalar_path_matches_vector(self):
        """单元素走 _iv_one（标量 Newton），与 numpy 路径在随机输入上相差 ≤ 1e-12（含深虚值、实值、无效与越界）。"""
        rng = np.random.default_rng(7)
        n = 4000
        F = rng.uniform(5, 500, n)
        K = F * np.exp(rng.normal(0, 0.4, n))
        T = rng.uniform(1e-4, 1.5, n)
        call = rng.random(n) < 0.5
        sig = np.exp(rng.uniform(np.log(5e-4), np.log(6.0), n))
        px = black76(F, K, T, sig, call) * rng.choice([1.0, 1.0, 1.0, 0.5, 1.5], n)
        px[::97] = -1.0
        for lo, hi in ((1e-3, 5.0), (0.01, 10.0)):
            vec = implied_vol(px, F, K, T, call, lo, hi)
            one = np.array([implied_vol(px[i], F[i], K[i], T[i], call[i], lo, hi) for i in range(n)])
            np.testing.assert_array_equal(np.isnan(vec), np.isnan(one))
            ok = np.isfinite(vec)
            np.testing.assert_allclose(one[ok], vec[ok], rtol=1e-12, atol=0)

    def test_scalar_path_shapes(self):
        self.assertEqual(implied_vol(2.0, 100.0, 100.0, 0.05, True).shape, ())
        self.assertEqual(implied_vol(np.array([2.0]), 100.0, np.array([100.0]), 0.05, False).shape, (1,))
        self.assertAlmostEqual(float(implied_vol(black76(100.0, 90.0, 0.05, 0.3, False), 100.0, 90.0, 0.05, False)), 0.3, places=10)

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
