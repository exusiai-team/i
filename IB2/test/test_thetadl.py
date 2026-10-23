"""thetadl 离线测试：假客户端，不联网。python IB2/test/test_thetadl.py"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T  # noqa: E402


def _raw(a: date, b: date) -> pl.DataFrame:
    days = [a + timedelta(days=i) for i in range((b - a).days + 1)]
    return pl.DataFrame({
        "created": [datetime(d.year, d.month, d.day, 17, 15) for d in days],
        "expiration": [str(d + timedelta(days=7)) for d in days], "strike": [100.0] * len(days),
        "right": ["PUT"] * len(days), "bid": [1.0] * len(days), "ask": [1.1] * len(days), "close": [1.05] * len(days),
        "volume": [1] * len(days), "bid_size": [1] * len(days), "ask_size": [1] * len(days)})


class Fake:
    """> max_days 天的请求报"太大"；flaky 次数内先报瞬时错误；nodata 里的月份报无数据。"""

    def __init__(self, max_days=40, flaky=0, nodata=()):
        self.max_days, self.flaky, self.nodata, self.calls = max_days, flaky, set(nodata), []

    def option_history_eod(self, start_date, end_date, symbol, expiration, right, max_dte, strike_range):
        self.calls.append((symbol, start_date, end_date, max_dte, strike_range))
        if self.flaky > 0:
            self.flaky -= 1
            raise RuntimeError("StatusCode.UNAVAILABLE connection reset")
        if (end_date - start_date).days > self.max_days:
            raise RuntimeError("LARGE_REQUEST: the request asking for too much data")
        df = _raw(start_date, end_date).filter(
            ~pl.struct(y=pl.col("created").dt.year(), m=pl.col("created").dt.month())
            .map_elements(lambda r: (r["y"], r["m"]) in self.nodata, return_dtype=pl.Boolean))
        if df.is_empty():      # 真实服务端：区间内完全没有数据才报 NoData
            raise RuntimeError("NoDataFoundError No data found for request")
        return df


def test_plan_names_compatible_with_data_py(tmp: Path):
    jobs = T.plan_series("option-eod", ["SPXW"], date(2023, 6, 1), date(2023, 8, 31), "month",
                         {"max_dte": 60, "right": "both"}, tmp)
    assert [j.path.name for j in jobs] == [f"SPXW_eod_dte60_2023{m:02d}.parquet" for m in (6, 7, 8)]
    assert not any(j.partial for j in jobs)
    # strike_range 的文件名不能被 data.load 的 "SPXW_eod_dte60_*" 通配到
    j2 = T.plan_series("option-eod", ["SPXW"], date(2023, 6, 1), date(2023, 6, 30), "month",
                       {"max_dte": 60, "strike_range": 40, "right": "both"}, tmp)
    assert j2[0].path.name == "SPXW_eod_sr40_dte60_202306.parquet"
    assert not Path(j2[0].path.name).match("SPXW_eod_dte60_*.parquet")
    # hive 端点写进月分区；被 --end 截断的月、未走完的当月都不下（分区里只有整月）
    assert jobs[0].path.parent == tmp / "option_eod" / "underlying=SPXW" / "year=2023" / "month=06"
    assert T.plan_series("option-eod", ["SPY"], date(2023, 6, 1), date(2023, 6, 15), "month", {"max_dte": 5}, tmp) == []
    j4 = T.plan_series("option-eod", ["SPY"], T.last_complete_day().replace(day=1), date(2100, 1, 1), "month",
                       {"max_dte": 5}, tmp)
    assert all(j.b == T._chunk_end(j.a, "month") and not j.partial for j in j4)
    # 起点取整到月初、--chunk 对 hive 端点无效
    j5 = T.plan_series("option-eod", ["SPY"], date(2023, 6, 10), date(2023, 7, 31), "quarter", {"max_dte": 5}, tmp)
    assert [(j.a, j.b) for j in j5] == [(date(2023, 6, 1), date(2023, 6, 30)), (date(2023, 7, 1), date(2023, 7, 31))]


def test_quarter_split_retry_nodata(tmp: Path):
    fake = Fake(max_days=40, flaky=1, nodata={(2023, 8)})
    logs = []
    dl = T.Downloader(fake, rpm=1e9, retries=2, log=logs.append, slots=1)   # 请求次数断言依赖串行学习块长
    # 切块逻辑与端点无关：直接给季度块（hive 端点的 plan_series 只出整月）
    jobs = [T.Job("option-eod", "QQQ", a, b, tmp / "QQQ" / f"QQQ_eod_dte30_{a:%Y%m%d}_{b:%Y%m%d}.parquet", {"max_dte": 30})
            for a, b in ((date(2023, 6, 1), date(2023, 6, 30)), (date(2023, 7, 1), date(2023, 9, 30)))]
    with patch.object(T.time, 'sleep'):
        st = dl.run(jobs)
    assert st["ok"] == len(jobs) and not st["fail"], st
    q2 = pl.read_parquet(jobs[0].path)          # 2023-06（Q2 块只剩 6 月）：30 天 ≤ 40 → 一次（外加一次瞬时错误重试）
    assert q2["created"].dt.date().min() == date(2023, 6, 1) and q2["created"].dt.date().max() == date(2023, 6, 30)
    q3 = pl.read_parquet(jobs[1].path)          # 7–9 月：92 天 > 40 → 逐层二分；8 月没数据
    assert q3["created"].dt.date().n_unique() == 31 + 30 and q3["created"].dt.date().max() == date(2023, 9, 30)
    assert len([c for c in fake.calls if c[1] >= date(2023, 7, 1)]) == 6   # 学习安全块长，少一次过大请求
    assert any("split" in s for s in logs) and any("retry" in s for s in logs)
    n = len(fake.calls)
    assert dl.run(jobs)["ok"] == 0 and len(fake.calls) == n   # 第二次全部命中缓存，不再请求


def test_nodata_marker(tmp: Path):
    fake = Fake(nodata={(2023, 6)})
    dl = T.Downloader(fake, rpm=1e9, log=lambda s: None)
    jobs = T.plan_series("option-eod", ["XYZ"], date(2023, 6, 1), date(2023, 6, 30), "month", {"max_dte": 5}, tmp)
    dl.run(jobs)
    assert jobs[0].nodata.exists() and not jobs[0].path.exists() and jobs[0].done()


def test_events(tmp: Path):
    ev = pl.DataFrame({"sym": ["AAPL", "MSFT"], "entry": [date(2024, 1, 31), date(2024, 1, 30)],
                       "exit": [date(2024, 2, 1), date(2024, 1, 31)]})
    f = tmp / "ev.parquet"
    ev.write_parquet(f)
    jobs = T.plan_events(f, {"max_dte": 21, "right": "both"}, tmp / "earn")
    assert [j.path.name for j in jobs] == ["AAPL_20240131.parquet", "MSFT_20240130.parquet"]
    fake = Fake()
    T.Downloader(fake, rpm=1e9, log=lambda s: None).run(jobs)
    assert all(j.path.exists() for j in jobs) and all(c[3] == 21 for c in fake.calls)


def test_lock(tmp: Path):
    with T.SingleSession(tmp):
        try:
            with T.SingleSession(tmp):
                raise AssertionError("second session must be refused")
        except SystemExit:
            pass
    (tmp / ".thetadl.lock").write_text("999999")       # 死进程留下的旧锁自动清理
    with T.SingleSession(tmp):
        pass
    # PID 被别的进程复用（存活但不是下载进程）时不误拦
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "sellput/explore/theta_value/run.py"])
    time.sleep(0.5)                     # 等子进程 exec 完，免得读到父进程的命令行
    try:
        (tmp / ".thetadl.lock").write_text(str(other.pid))
        with T.SingleSession(tmp):      # 新版 run.py（或其子进程）不拦
            pass
    finally:
        other.kill()
    # 旧版 thetadl 下载进程（命令行含 thetadl）仍然拦住
    old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "thetadl.py"])
    time.sleep(0.5)
    try:
        (tmp / ".thetadl.lock").write_text(str(old.pid))
        try:
            with T.SingleSession(tmp):
                raise AssertionError("legacy downloader must block")
        except SystemExit:
            pass
    finally:
        old.kill()


def test_rate_limiter():
    rl = T.RateLimiter(rpm=600)       # 0.1s 间隔
    t0 = T.time.monotonic()
    for _ in range(4):
        rl.acquire()
    assert T.time.monotonic() - t0 >= 0.29


if __name__ == "__main__":
    import time as _time
    real_sleep = _time.sleep
    test_rate_limiter()
    for fn in (test_plan_names_compatible_with_data_py, test_quarter_split_retry_nodata, test_nodata_marker,
               test_events, test_lock):
        with tempfile.TemporaryDirectory() as d:
            fn(Path(d))
        T.time.sleep = real_sleep
        print("ok", fn.__name__)
    print("ok test_rate_limiter")
