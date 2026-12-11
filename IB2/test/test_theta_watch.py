"""theta-queue 看门狗（sellput/explore/theta_standard/watch.py）的决定逻辑：纯函数，不联网。
uv run python -B -m pytest IB2/test/test_theta_watch.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_p = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard' / 'watch.py'
_spec = importlib.util.spec_from_file_location('theta_watch', _p)
watch = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = watch
_spec.loader.exec_module(watch)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def run(rid, status, started_min_ago):
    return {'id': rid, 'status': status, 'created_at': (NOW - timedelta(minutes=started_min_ago)).isoformat(),
            'run_started_at': (NOW - timedelta(minutes=started_min_ago)).isoformat()}


@pytest.mark.parametrize('state, runs, updated_min, stale, cancel, dispatch', [
    ('disabled_manually', [], None, True, [], False),                          # 停用：什么都不做
    ('active', [], None, False, [], True),                                     # 链断了：派
    ('active', [run(1, 'in_progress', 60), run(2, 'pending', 1)], 1, True, [], False),   # 正常
    ('active', [run(1, 'in_progress', 60), run(2, 'pending', 1)], 30, True, [1], False),  # 卡死、有排队：只取消
    ('active', [run(1, 'in_progress', 60)], 30, True, [1], True),              # 卡死、没排队：取消并派
    ('active', [run(1, 'in_progress', 10)], 30, True, [], False),              # 刚开跑：不算卡死
    ('active', [run(1, 'in_progress', 60)], 30, False, [], False),             # 不带 --stale：不判卡死
])
def test_decide(state, runs, updated_min, stale, cancel, dispatch):
    updated = NOW - timedelta(minutes=updated_min) if updated_min is not None else None
    assert watch.decide(state, runs, updated, NOW, stale) == (cancel, dispatch)
