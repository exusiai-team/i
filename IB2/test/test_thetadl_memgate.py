"""thetadl 逐日任务的内存闸（MemGate）与一天的内存预估（Downloader._day_est）。不联网。
uv run python -B -m pytest IB2/test/test_thetadl_memgate.py -q
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import thetadl as T  # noqa: E402


def _after(fn, delay=0.3):
    t = threading.Timer(delay, fn)
    t.start()
    return t


def test_gate_blocks_over_budget_until_release():
    g = T.MemGate(budget=10, floor=0, probe=lambda: None)
    g.acquire(6)
    t0 = time.monotonic()
    _after(lambda: g.release(6))
    g.acquire(6)                              # 6 + 6 > 10：等第一份放掉
    assert time.monotonic() - t0 >= 0.25
    assert g.waits == 1 and g.running == 1


def test_gate_always_admits_first_even_if_huge_or_low_memory():
    g = T.MemGate(budget=10, floor=5e9, probe=lambda: (1e9, 16e9))
    g.acquire(100)                            # 没有在跑的：照放，不会卡死
    assert g.running == 1 and g.waits == 0


def test_gate_waits_while_available_below_floor():
    avail = [1e9]
    g = T.MemGate(budget=1e12, floor=3e9, probe=lambda: (avail[0], 16e9))
    g.acquire(1)
    t0 = time.monotonic()
    _after(lambda: avail.__setitem__(0, 8e9))
    g.acquire(1)                              # 可用 1 GB < 3 GB：等到回升（定时重查）
    assert time.monotonic() - t0 >= 0.25 and g.running == 2


def test_gate_budget_from_total_memory():
    g = T.MemGate(probe=lambda: (8e9, 16e9))
    assert g.budget == 16e9 * T.MEM_SHARE and g.floor == T.MEM_FLOOR_GB * 1e9


class _Job:
    endpoint, sym, params = 'option-quote', 'NDXP', {'max_dte': 45}

    def __init__(self, partdir):
        self.partdir = partdir


def test_day_est_from_parts_then_default(tmp_path):
    d = T.Downloader(client=None, slots=4)
    d._gate = T.MemGate(budget=8e9, floor=0, probe=lambda: None)
    job = _Job(tmp_path / 'x.parts')
    assert d._day_est(job) == 8e9 / 4                       # 头一回：预算 ÷ 槽数
    job.partdir.mkdir()
    for n in (100, 300):
        pl.DataFrame({'a': list(range(n))}).write_parquet(job.partdir / f'{n}.parquet')
    d2 = T.Downloader(client=None, slots=4)
    d2._gate = d._gate
    assert d2._day_est(job) == 300 * T.MEM_PER_ROW          # 续下：已落盘日分片的最大行数


def test_day_est_per_endpoint_quote_band_fills_slots(tmp_path):
    """option-quote-band 按 MEM_PER_ROW_BY 估（逐合约小表，2026-12-03 实测 60 B/行）；QQQ 1 秒一天 ~760 万行时，
    16 GB runner 的预算放得下 ≥ 4 天（4 槽占满）。其它端点仍按 MEM_PER_ROW。"""
    d = T.Downloader(client=None, slots=4)
    d._gate = T.MemGate(budget=16e9 * T.MEM_SHARE, floor=0, probe=lambda: None)
    band, quote = _Job(tmp_path / 'b.parts'), _Job(tmp_path / 'q.parts')
    band.endpoint, band.sym, band.params = 'option-quote-band', 'QQQ', {'interval': '1s', 'band': 5, 'nexp': 3}
    d._day_rows[d._rows_key(band)] = 7.6e6
    d._day_rows[d._rows_key(quote)] = 7.6e6
    assert d._day_est(band) == 7.6e6 * T.MEM_PER_ROW_BY['option-quote-band']
    assert d._day_est(quote) == 7.6e6 * T.MEM_PER_ROW
    assert d._gate.budget // d._day_est(band) >= 4 > d._gate.budget // d._day_est(quote)
