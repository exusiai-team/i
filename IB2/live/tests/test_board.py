"""dry 报价面板（broker/board.py）与事件行（live/console.py）：定宽对齐、纯 ASCII、不加颜色。"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from rich.console import Console  # noqa: E402

from live import console  # noqa: E402
from live.broker.board import JobRow, LegQ, combo, leg_name, panel, tick_line  # noqa: E402
from live.core.plugin import Contract  # noqa: E402

E = date(2026, 11, 3)
S276, L270 = Contract("OPT", "IWM", expiry=E, strike=276.0, right="P"), Contract("OPT", "IWM", expiry=E, strike=270.0, right="P")
BTC, ETH, LTC = (Contract("CRYPTO", s, "PAXOS") for s in ("BTC", "ETH", "LTC"))
T = datetime(2026, 11, 2, 13, 45, 12)


def q(b, a, age=0.5):
    return LegQ(b, a, age)


def render(t) -> list[str]:
    c = Console(width=200, color_system=None, highlight=False)
    with c.capture() as cap:
        c.print(t)
    return [x.rstrip() for x in cap.get().splitlines()]


def test_combo_quote():
    """卖 276P 0.82/0.86、买 270P 0.15/0.16：买进组合付 0.16 − 0.82 = −0.66（ask），卖出得 0.15 − 0.86 = −0.71（bid）。"""
    b, a = combo([-1, 1], [q(0.82, 0.86), q(0.15, 0.16)])
    assert round(b, 2) == -0.71 and round(a, 2) == -0.66
    assert combo([-1, 1], [LegQ(), q(0.15, 0.16)]) is None


def test_leg_name():
    assert leg_name(S276) == "IWM 2026-11-03 276P"
    assert leg_name(BTC) == "BTC"
    assert leg_name(Contract("CASH", "EUR", "IDEALPRO")) == "EUR.USD"
    assert leg_name(Contract("FUT", "ES", "CME", expiry=date(2026, 12, 18))) == "ES 2026-12"


def test_iwmw_panel():
    row = JobRow("iwm_fri2", [(S276, -1), (L270, 1)], [2, 2], qty=12)
    qs = [q(0.82, 0.86), q(0.15, 0.16)]
    head, combo_row, short, long_ = render(panel([(row.cells(timedelta(minutes=14, seconds=48), qs, -0.67), "credit $804")]))
    assert head.split() == ["JOB", "LEFT", "QTY", "LEG", "BID", "ASK", "LIM", "POS", "NOTE"]
    assert combo_row.split() == ["iwm_fri2", "14:48", "x12", "combo", "-0.71", "-0.66", "-0.67", "60%", "credit", "$804"]
    assert short.split() == ["-1", "IWM", "2026-11-03", "276P", "0.82", "0.86"]
    assert long_.split() == ["+1", "IWM", "2026-11-03", "270P", "0.15", "0.16"]
    for col in ("BID", "ASK"):                                   # 数字列右对齐：各行在同一列结束
        end = head.index(col) + len(col)
        assert combo_row[end - 1] != " " and short[end - 1] != " " and short[end:end + 1] in ("", " ")


def test_panel_columns_line_up_across_jobs():
    single, spread = JobRow("single", [(BTC, 1)], [2]), JobRow("stagger-a", [(ETH, -1), (LTC, 3)], [2, 2])
    b, e, l_ = q(77126.75, 77129.0), q(2238.6, 2238.75, age=9), q(55.07, 55.1)
    lines = render(panel([(single.cells(timedelta(seconds=7), [b], 77128.35), ""),
                          (spread.cells(timedelta(seconds=5), [e, l_], -2073.36), "")]))
    assert len(lines) == 1 + 2 + 3                               # 列名 + 每单 combo 行 + 每条腿一行
    assert lines[1].split()[3:6] == ["combo", "-", "-"]          # 单腿买 1 份：combo 不另写
    assert lines[5].split()[:2] == ["+3", "LTC"]
    lim_end = lines[0].index("LIM") + 3
    assert lines[1][lim_end - 8:lim_end] == "77128.35" and lines[3][lim_end - 8:lim_end] == "-2073.36"
    assert all(x.isascii() for x in lines) and "NOTE" not in lines[0]


def test_tick_line_and_events_share_columns():
    row = JobRow("stagger-a", [(ETH, -1), (LTC, 3)], [2, 2])
    c = row.cells(timedelta(seconds=13), [q(2237.15, 2237.35), q(55.13, 55.16)], -2071.81)
    w = console.job_width(["stagger-a"])
    tick = tick_line(T, c, "", w)
    ev = console.line(T, "stagger-a", "open", "卖 ETH / 买 3 LTC")
    assert tick.split()[:4] == ["13:45:12", "stagger-a", "tick", "0:13"]
    assert tick.index("tick") == ev.index("open")                # 时刻、Job、kind 三列与事件行对齐
    assert tick.endswith("-1 ETH 2237.15/2237.35  +3 LTC 55.13/55.16")
    assert console.line(T, "", "start", "strategy=drill").split()[:3] == ["13:45:12", "-", "start"]


def test_summary():
    a = JobRow("a", [(BTC, 1)], [2])
    a.cells(timedelta(seconds=9), [q(1.0, 1.1)], 1.05)
    a.cells(timedelta(seconds=8), [q(1.0, 1.2)], 1.06)
    s = a.summary()
    assert s["lines"] == 2 and s["limit"] == [1.05, 1.06] and s["last"] == 1.06
    assert a.summary_text() == "2 ticks, 2 priced, lim 1.05..1.06, last 1.06"
    assert JobRow("b", [(BTC, 1)], [2]).summary_text() == "0 ticks, none priced"
