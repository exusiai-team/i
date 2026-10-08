"""重下载续传不得重置旧数据的原始校验基线。"""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

IB2 = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('raw_refresh_runner', IB2 / 'sellput/explore/theta_raw_refresh/refresh.py')
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
spec = importlib.util.spec_from_file_location('raw_refresh_verifier', IB2 / 'sellput/explore/theta_raw_refresh/verify_refresh.py')
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)


class ResumeInventoryTests(unittest.TestCase):
    def run_plan(self, root, legacy):
        with patch.object(R, 'HERE', root), patch.object(R, 'inventory', return_value=([], legacy, 0)), \
                patch.object(sys, 'argv', ['refresh.py', '--plan']), contextlib.redirect_stdout(io.StringIO()):
            return R.main()

    def test_resume_preserves_original_timestamp_and_hashes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy = [{'path': 'QQQ/source.parquet', 'bytes': 3, 'sha256': 'original'}]
            (root / 'manifest.json').write_text(json.dumps({'created_utc': 'initial', 'legacy': legacy}))
            self.assertEqual(self.run_plan(root, legacy), 0)
            manifest = json.loads((root / 'manifest.json').read_text())
            self.assertEqual(manifest['created_utc'], 'initial')
            self.assertEqual(manifest['legacy'], legacy)

    def test_changed_or_missing_legacy_file_cannot_reset_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            original = [{'path': 'QQQ/source.parquet', 'bytes': 3, 'sha256': 'original'}]
            path = root / 'manifest.json'
            path.write_text(json.dumps({'created_utc': 'initial', 'legacy': original}))
            before = path.read_bytes()
            for current in ([], [{**original[0], 'sha256': 'changed'}]):
                with self.subTest(current=current), self.assertRaisesRegex(RuntimeError, 'legacy changed'):
                    self.run_plan(root, current)
                self.assertEqual(path.read_bytes(), before)


class RawEvidenceTests(unittest.TestCase):
    def test_existing_raw_file_requires_sdk_equality_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache = root / 'raw'
            cache.mkdir()
            path = cache / 'QQQ_stock_eod_20240102_20240102.parquet'
            R.pl.DataFrame({'created': [datetime(2024, 1, 2)], 'close': [400.0]}).write_parquet(path)
            (root / 'manifest.json').write_text(json.dumps({'legacy': [], 'jobs': [{
                'endpoint': 'stock-eod', 'sym': 'QQQ', 'start': '2024-01-02', 'end': '2024-01-02',
                'path': str(path), 'params': {}, 'partial': False}]}))
            for verified in ({}, {path.name: {'sha256': V.sha(path), 'sdk_frame_equal': False}}):
                with self.subTest(verified=verified):
                    (root / 'progress.json').write_text(json.dumps({'verified': verified}))
                    with patch.object(V, 'HERE', root), patch.object(V.T, 'CACHE', cache), \
                            contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(V.main(), 1)
                    report = json.loads((root / 'verification.json').read_text())
                    self.assertEqual(report['complete'], 1)
                    self.assertEqual(report['unverified_raw'], [path.name])
                    self.assertEqual(report['consumer_checks'], [])
                    self.assertFalse(report['passed'])


if __name__ == '__main__':
    unittest.main()
