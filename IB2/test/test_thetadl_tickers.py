"""代码有效区间与改名接续（thetadl.TICKER_SPANS / RENAMES / splice）离线单测。
uv run python -B -m pytest IB2/test/test_thetadl_tickers.py -q
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T  # noqa: E402

P = {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}


def _months(jobs, sym):
    return [j.a.strftime("%Y%m") for j in jobs if j.sym == sym]


def test_plan_series_skips_months_outside_ticker_span(tmp_path):
    """整月落在代码有效区间外的块不规划：META 2022-06 起、FB 到 2022-06、PLTR 上市当月 2020-09 起；没记的标的不限。"""
    jobs = T.plan_series("option-quote", ["META", "FB", "PLTR", "QQQ"], date(2020, 1, 1), date(2022, 12, 31), P, tmp_path,
                         first=date(2016, 1, 1))
    assert _months(jobs, "META")[0] == "202206" and len(_months(jobs, "META")) == 7
    assert _months(jobs, "FB")[-1] == "202206" and len(_months(jobs, "FB")) == 30
    assert _months(jobs, "PLTR")[0] == "202009"
    assert len(_months(jobs, "QQQ")) == 36


def test_splice_reads_old_ticker_before_rename():
    """META 跨启用日：启用日前读 FB、启用日起读 META，按日期接起来；两段都没有缓存时给空结果。"""
    calls = []

    def read(sym, a, b):
        calls.append((sym, a, b))
        return pl.DataFrame({"date": [a, b], "sym": [sym, sym]})
    df = T.splice("META", date(2022, 1, 1), date(2022, 12, 31), read, pl.DataFrame)
    assert calls == [("FB", date(2022, 1, 1), date(2022, 6, 8)), ("META", date(2022, 6, 9), date(2022, 12, 31))]
    assert df["sym"].to_list() == ["FB", "FB", "META", "META"]
    calls.clear()
    df = T.splice("META", date(2021, 1, 1), date(2021, 12, 31), read, pl.DataFrame)   # 整段在启用日前：只读 FB
    assert calls == [("FB", date(2021, 1, 1), date(2021, 12, 31))] and set(df["sym"]) == {"FB"}
    empty = T.splice("META", date(2021, 1, 1), date(2022, 12, 31), lambda *a: None, lambda: "空")
    assert empty == "空"


def test_splice_returns_none_when_no_rename_applies():
    """没有改名、或整段在启用日之后：返回 None，调用方照常读本代码。"""
    boom = lambda *a: (_ for _ in ()).throw(AssertionError("不该读"))
    assert T.splice("QQQ", date(2020, 1, 1), date(2022, 12, 31), boom, pl.DataFrame) is None
    assert T.splice("META", date(2022, 6, 9), date(2022, 12, 31), boom, pl.DataFrame) is None


def test_splice_drops_columnless_empty_frames():
    """raw 视图没有缓存时是零列空表：拼接前丢掉，不和有列的那段冲突。"""
    df = T.splice("META", date(2022, 1, 1), date(2022, 12, 31),
                  lambda s, a, b: pl.DataFrame() if s == "FB" else pl.DataFrame({"x": [1]}), pl.DataFrame)
    assert df.to_dict(as_series=False) == {"x": [1]}


def test_all_dte_only_for_trade_quote(tmp_path, monkeypatch, capsys):
    """SYM:all 只给 trade_quote（max_dte=None、文件名 dteNone）；报价类仍须 SYM:N。"""
    import pytest
    seen = []
    monkeypatch.setattr(T, 'plan_series', lambda ep, syms, a, b, p, cache=None, first=None: seen.append(p) or [])
    T.main(['option-trade-quote', 'SPY:all', 'NDXP:10', '--tier', 'standard', '--start', '2024-01-01',
            '--end', '2024-01-31', '--plan', '--cache', str(tmp_path)])
    assert [p['max_dte'] for p in seen] == [None, 10]
    with pytest.raises(SystemExit):
        T.main(['option-quote', 'SPY:all', '--tier', 'standard', '--start', '2024-01-01', '--end', '2024-01-31',
                '--plan', '--cache', str(tmp_path)])
    assert T._name('option-trade-quote', 'SPY', {'max_dte': None, 'start': '0930', 'end': '1615'},
                   T.date(2024, 1, 1), T.date(2024, 1, 31)).endswith('_dteNone_202401.parquet')
