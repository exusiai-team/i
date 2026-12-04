"""download/tdxclient.py 离线验收：原生格式原样返回、断线换新客户端、计量。
python -B -m pytest IB2/test/test_tdxclient.py"""
import sys
from pathlib import Path

import polars as pl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import tdxclient as X  # noqa: E402


# ------------------------------------------------------------------ 断线换新客户端
class _FakeMD:
    def __init__(self, gen, fail):
        self.gen, self.fail = gen, fail

    def option_list_strikes(self, symbol, expiration):
        if self.fail:
            raise self.fail
        return pl.DataFrame({'strike': [100.0 + self.gen]})

    def option_history_quote(self, symbol, expiration, **kw):
        return pl.DataFrame({'symbol': ['QQQ'], 'ms_of_day': [34_440_000], 'bid': [0.0], 'ask': [0.0],
                             'date': [20240611], 'expiration': [20240614], 'strike': [404.78], 'right': ['C']})


class _FakeClient(X.Client):
    """不联网：_connect 交出 _FakeMD；first_fail 只让第 0 代客户端报这个错。"""

    def __init__(self, first_fail=None, connect_fail=False):
        self.first_fail, self.connect_fail, self.built = first_fail, connect_fail, 0
        self._env, self._slots = None, None
        import threading
        self._lock = threading.Lock()
        self._gen = self.reconnects = 0
        self.meter = X.Meter(2)
        self._client, self._raw_md = self._connect()
        self._md = X._Guarded(self)

    def _connect(self):
        if self.built and self.connect_fail:
            raise RuntimeError('login failed')
        md = _FakeMD(self.built, self.first_fail if self.built == 0 else None)
        self.built += 1
        return object(), md


def test_native_frame_returned_as_is():
    """期权数据端点不转格式：列、类型、值（含"没有价格"的 0）原样，行数计进计量。"""
    c = _FakeClient()
    out = c.option_history_quote('QQQ', '2024-06-14', date='2024-06-11')
    assert out.equals(_FakeMD(0, None).option_history_quote('QQQ', '20240614'))
    assert c.meter.snapshot()['rows'] == 1


NET = RuntimeError('NetworkError: transport error (connection_closed): h2 connection closed: connection reset')


def test_broken_reconnects_and_reraises():
    c = _FakeClient(first_fail=NET)
    with pytest.raises(RuntimeError, match='transport error'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 1 and c.built == 2
    assert c.option_list_strikes('QQQ', '2024-06-21')['strike'].to_list() == [101.0]   # 新客户端


def test_concurrent_breaks_reconnect_once():
    c = _FakeClient(first_fail=NET)
    calls = [c._md.option_list_strikes for _ in range(4)]       # 4 个线程都在第 0 代上发出请求
    for fn in calls:
        with pytest.raises(RuntimeError):
            fn('QQQ', '2024-06-21')
    assert c.reconnects == 1 and c.built == 2


def test_other_errors_do_not_reconnect():
    c = _FakeClient(first_fail=RuntimeError('NoDataFoundError: No data found'))
    with pytest.raises(RuntimeError, match='No data'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 0 and c.built == 1


def test_reconnect_failure_keeps_old_and_reraises(capsys):
    c = _FakeClient(first_fail=NET, connect_fail=True)
    with pytest.raises(RuntimeError, match='transport error'):
        c.option_list_strikes('QQQ', '2024-06-21')
    assert c.reconnects == 0 and 'WARN tdxclient 换新客户端失败' in capsys.readouterr().out


def test_broken_patterns():
    assert X.broken(NET) and X.broken(RuntimeError('Stream removed'))
    assert not X.broken(RuntimeError('RESOURCE_EXHAUSTED: Too many concurrent requests'))


# ------------------------------------------------------------------ 计量（诊断行）
def test_guarded_counts_calls_and_fails():
    c = _FakeClient(first_fail=RuntimeError('NoDataFoundError: No data found'))
    with pytest.raises(RuntimeError):
        c.option_list_strikes('QQQ', '2024-06-21')
    s = c.meter.snapshot()
    assert (s['calls'], s['fails']) == (1, 1)
    assert c.meter._n == 0                           # 抛错也退出在途


def test_meter_busy_caps_at_slots(monkeypatch):
    """3 个调用同时在途、槽数 2：load 按 3 记，busy 按 2 记；槽占用 100%，每次服务耗时 = busy / 调用数。"""
    now = [0.0]
    monkeypatch.setattr(X.time, 'monotonic', lambda: now[0])
    m = X.Meter(2)
    a = m.snapshot()
    for _ in range(3):
        m.enter()
    now[0] = 10.0
    for _ in range(3):
        m.leave(True)
    m.add_rows(30_000)
    b = m.snapshot()
    assert (b['load'], b['busy'], b['calls'], b['rows']) == (30.0, 20.0, 3, 30_000)
    line = X.diagnose(a, b)
    assert line.startswith('诊断 0m：SDK 调用 3 次（失败 0）· 槽占用 100%')
    assert '每次 6.67s' in line and '每次 10.0千行' in line and '3 千行/s' in line and '在途均值 3.0' in line


def test_diagnose_without_calls_or_slots():
    a = {'t': 0.0, 'calls': 0, 'fails': 0, 'rows': 0, 'load': 0.0, 'busy': 0.0, 'slots': 0}
    b = {**a, 't': 300.0}
    assert X.diagnose(a, b) == '诊断 5m：SDK 调用 0 次（失败 0）· 槽占用 — · 每次 — · 每次 —行 · 0 千行/s · 在途均值 0.0'
