"""报表：结果登记表 results.csv 的行、RESULT.md 总览表在标记之间重写、注册表取策略。"""
import tempfile
import unittest
from pathlib import Path

import polars as pl

from scripts.evaluate import report
from scripts.plugin import registry


ROW = dict(name="weekday_spreads:VS15", status="默认", engine="scripts", full_cagr=0.5, full_dd=-0.1, full_calmar=5.0,
           full_sharpe=3.21, is_cagr=0.45, is_dd=-0.1, oos_cagr=0.9, oos_dd=-0.08, m1_cagr=0.55, m1_dd=-0.15, m1_calmar=3.67,
           tail3=-0.29, tail12=-0.5, fallback=0.1, n_trades=500, updated="2026-10-10")


class Rows(unittest.TestCase):
    def test_upsert_replaces_same_name(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "results.csv"
            report.upsert([ROW], p)
            report.upsert([{**ROW, "full_cagr": 0.6}], p)
            t = pl.read_csv(p)
            self.assertEqual(t.height, 1)
            self.assertAlmostEqual(t["full_cagr"][0], 0.6)

    def test_upsert_old_csv_without_new_column(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "results.csv"
            pl.DataFrame([{k: v for k, v in ROW.items() if k != "full_sharpe"}]).write_csv(p)
            report.upsert([{**ROW, "name": "weekday_spreads:VS1"}], p)
            t = pl.read_csv(p).sort("name")
            self.assertEqual(t["full_sharpe"].to_list(), [3.21, None])


class Markdown(unittest.TestCase):
    def test_table_sorted_by_calmar_between_markers(self):
        rows = [ROW, {**ROW, "name": "weekday_spreads:VS1", "status": "可选", "full_calmar": 6.0}]
        with tempfile.TemporaryDirectory() as d:
            md = Path(d) / "RESULT.md"
            md.write_text("头\n<!-- overview:start -->\n旧表\n<!-- overview:end -->\n尾\n", encoding="utf-8")
            report.write_overview(pl.DataFrame(rows), md)
            s = md.read_text(encoding="utf-8")
        self.assertTrue(s.startswith("头\n<!-- overview:start -->\n| # |"))
        self.assertLess(s.index("**VS1**"), s.index("**VS15**"))
        self.assertIn("50.0% / −10.0%", s)
        self.assertIn("| 5.00 | 3.21 |", s)
        self.assertTrue(s.rstrip().endswith("尾"))
        self.assertNotIn("旧表", s)


class Registry(unittest.TestCase):
    def test_get(self):
        self.assertEqual(registry.get("VS15").name, "VS15")
        self.assertEqual(registry.get("vs15").name, "VS15")                  # 文件名 = 默认变体
        self.assertEqual(registry.get("vs15:VS1").name, "VS1")
        self.assertIn("vs15:VS1", registry.names())
        with self.assertRaises(KeyError):
            registry.get("nope")


if __name__ == "__main__":
    unittest.main()
