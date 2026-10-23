"""theta_value/run.py 的批次重试：有进展就一直重试，连续 STALLS 轮没有新块才失败。
python -B -m unittest discover -s IB2/test -p 'test_theta*.py' -v
"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_value'))
import run as R  # noqa: E402


def drive(codes, counts):
    """T.main 依次返回 codes，batch_files 依次返回 counts 个文件；返回 download 的结果和 T.main 的调用次数。"""
    main = iter(codes)
    files = iter(counts)
    with patch.object(R.T, 'main', side_effect=lambda argv: next(main)) as m, \
            patch.object(R, 'batch_files', side_effect=lambda row: dict.fromkeys(range(next(files)), 1)), \
            patch.object(R.M, 'argv', return_value=[]), patch.object(R.time, 'sleep'), \
            contextlib.redirect_stdout(io.StringIO()):
        return R.download({'batch': 'b'}), m.call_count


class DownloadRetry(unittest.TestCase):
    def test_keeps_retrying_while_blocks_land(self):
        # 30 轮失败、每轮都多下一块，只要每轮都有进展就不设轮数上限，最后一轮成功
        ok, calls = drive([1] * 30 + [0], range(31))
        self.assertTrue(ok)
        self.assertEqual(calls, 31)

    def test_gives_up_after_stalls_without_progress(self):
        ok, calls = drive([1] * 10, [5, 6, 6, 6, 6, 6])
        self.assertFalse(ok)
        self.assertEqual(calls, 1 + R.STALLS)

    def test_progress_resets_stall_count(self):
        ok, calls = drive([1, 1, 1, 1, 1, 0], [5, 5, 5, 6, 6, 6])
        self.assertTrue(ok)
        self.assertEqual(calls, 6)


if __name__ == '__main__':
    unittest.main()
