"""scripts/bitcheck.py 的纯函数：表摘要、代码指纹、分组、比较。整套核对（导出 base、子进程回测）靠命令行实跑。"""
import tempfile
import unittest
from pathlib import Path

import polars as pl

from scripts import bitcheck as B


class Digest(unittest.TestCase):
    def setUp(self):
        self.df = pl.DataFrame({"a": [1, 2, 3], "b": [0.1, 0.2, float("nan")], "c": ["x", None, "z"]})

    def test_same_frame_same_digest(self):
        self.assertEqual(B.frame_digest(self.df), B.frame_digest(self.df.clone()))

    def test_value_order_name_type_all_matter(self):
        d = B.frame_digest(self.df)
        self.assertNotEqual(d, B.frame_digest(self.df.with_columns(pl.lit(9).alias("a"))))
        self.assertNotEqual(d, B.frame_digest(self.df.reverse()))
        self.assertNotEqual(d, B.frame_digest(self.df.rename({"a": "aa"})))
        self.assertNotEqual(d, B.frame_digest(self.df.with_columns(pl.col("a").cast(pl.Int32))))
        self.assertNotEqual(d, B.frame_digest(self.df.with_columns(pl.col("b") + 1e-15)))


class Fingerprint(unittest.TestCase):
    def test_code_change_changes_key_tests_and_newlines_do_not(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            for p in ("scripts/a.py", "scripts/tests/test_a.py", "strategy/s.py", "download/paths.py", "scripts/_cache/x.py"):
                (r / p).parent.mkdir(parents=True, exist_ok=True)
                (r / p).write_bytes(b"x = 1\n")
            k = B.code_fingerprint(r)
            (r / "scripts/tests/test_a.py").write_bytes(b"x = 2\n")
            (r / "scripts/_cache/x.py").write_bytes(b"x = 2\n")
            (r / "strategy/s.py").write_bytes(b"x = 1\r\n")
            self.assertEqual(B.code_fingerprint(r), k)
            (r / "strategy/s.py").write_bytes(b"x = 2\n")
            self.assertNotEqual(B.code_fingerprint(r), k)

    def test_data_fingerprint_sees_new_files(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "a").mkdir()
            (r / "a" / "f.parquet").write_bytes(b"1")
            k = B.data_fingerprint(r)
            self.assertEqual(B.data_fingerprint(r), k)
            (r / "a" / "g.parquet").write_bytes(b"2")
            self.assertNotEqual(B.data_fingerprint(r), k)

    def test_data_fingerprint_ignores_mtime_sees_content(self):
        """只改修改时间（HF 下载、同步）不作废；parquet 大小变、.gaps.json 内容变（大小不变）都作废。"""
        import os
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "f.parquet").write_bytes(b"1")
            (r / "f.gaps.json").write_text('{"through": "2026-10-21"}')
            k = B.data_fingerprint(r)
            for f in r.iterdir():
                os.utime(f, (1e9, 1e9))
            self.assertEqual(B.data_fingerprint(r), k)
            (r / "f.gaps.json").write_text('{"through": "2026-10-22"}')
            k2 = B.data_fingerprint(r)
            self.assertNotEqual(k2, k)
            (r / "f.parquet").write_bytes(b"12")
            self.assertNotEqual(B.data_fingerprint(r), k2)


class Cache(unittest.TestCase):
    def test_errored_entry(self):
        self.assertTrue(B.errored(dict.fromkeys(B.TABLES, "error PermissionError: [WinError 5]")))
        self.assertFalse(B.errored(dict.fromkeys(B.TABLES, "0123abcd")))

    def test_write_json_atomic_retries_permission_error(self):
        import json
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "k.json"
            real, calls = os.replace, []

            def flaky(a, b):
                calls.append(1)
                if len(calls) < 3:
                    raise PermissionError(5, "denied")
                real(a, b)
            with mock.patch.object(B.os, "replace", flaky), mock.patch.object(B.time, "sleep"):
                self.assertTrue(B.write_json_atomic(p, {"b": 1, "a": 2}))
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"a": 2, "b": 1})
            self.assertEqual([f.name for f in Path(d).iterdir()], ["k.json"])           # 没留临时文件
            with mock.patch.object(B.os, "replace", side_effect=PermissionError(5, "denied")), mock.patch.object(B.time, "sleep"):
                self.assertFalse(B.write_json_atomic(p, {"c": 3}))
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"a": 2, "b": 1})   # 失败不动旧文件
            self.assertEqual([f.name for f in Path(d).iterdir()], ["k.json"])


class Plan(unittest.TestCase):
    def test_groups_balanced_contiguous_by_file(self):
        names = [f"vs15:V{i}" for i in range(8)] + ["l:L1", "l:L2", "soxl:S1", "v:V1"]
        g = B.groups(names, 3)
        self.assertEqual(sum(g, []), sorted(names, key=lambda n: n.split(":")[0]))     # 按文件排、文件内保持注册顺序
        self.assertEqual([len(b) for b in g], [4, 4, 4])
        self.assertEqual(B.groups(["l:L1"], 4), [["l:L1"]])
        self.assertEqual([len(b) for b in B.groups(names, 5)], [3, 3, 2, 2, 2])

    def test_compare(self):
        a = {"x|FULL|CAPITAL": {"equity": "1", "trades": "2", "events": "3"}, "y|FULL|CAPITAL": dict.fromkeys(B.TABLES, "e")}
        b = {"x|FULL|CAPITAL": {"equity": "1", "trades": "9", "events": "3"}, "z|FULL|CAPITAL": dict.fromkeys(B.TABLES, "e")}
        self.assertEqual(B.compare(a, b), ([("x|FULL|CAPITAL", "trades")], ["y|FULL|CAPITAL"], ["z|FULL|CAPITAL"]))


if __name__ == "__main__":
    unittest.main()
