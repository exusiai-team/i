"""dry 报价表（broker/board.py）：行情一行、每单一行、定宽对齐、纯 ASCII。"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from live.broker.board import JobRow, LegQ, Tape, combo  # noqa: E402
from live.core.plugin import Contract  # noqa: E402

E = date(2026, 11, 3)
S276, L270 = Contract("OPT", "IWM", expiry=E, strike=276.0, right="P"), Contract("OPT", "IWM", expiry=E, strike=270.0, right="P")
BTC, ETH, LTC = (Contract("CRYPTO", s, "PAXOS") for s in ("BTC", "ETH", "LTC"))
T = datetime(2026, 11, 2, 13, 45, 12)


def q(b, a, age=0.5):
    return LegQ(b, a, age)


def test_combo_quote():
    """卖 276P 0.82/0.86、买 270P 0.15/0.16：买进组合付 0.16 − 0.82 = −0.66（ask），卖出得 0.15 − 0.86 = −0.71（bid）。"""
    b, a = combo([-1, 1], [q(0.82, 0.86), q(0.15, 0.16)])
    assert round(b, 2) == -0.71 and round(a, 2) == -0.66
    assert combo([-1, 1], [LegQ(), q(0.15, 0.16)]) is None


def test_iwmw_block():
    row, tape = JobRow("iwm_fri2", [(S276, -1), (L270, 1)], [2, 2]), Tape()
    qs = [q(0.82, 0.86), q(0.15, 0.16)]
    out = tape.block(T, [("276P", 2, qs[0]), ("270P", 2, qs[1])],
                     [(row.cells(timedelta(minutes=14, seconds=48), qs, -0.67), "x 12 = credit $804")])
    market, head, line = out.split("\n")
    assert market == "13:45:12 | 276P 0.82 / 0.86 = | 270P 0.15 / 0.16 ="
    assert line.split("|")[1].split() == ["iwm_fri2", "14:48", "-276P", "+270P", "-0.71", "-0.66", "-0.67", "60%"]
    assert line.endswith("| x 12 = credit $804") and head.endswith("| note")
    assert out.isascii()


def test_columns_line_up_across_jobs_and_blocks():
    tape = Tape()
    single, spread = JobRow("single", [(BTC, 1)], [2]), JobRow("stagger-a", [(ETH, -1), (LTC, 3)], [2, 2])
    lines = []
    for i in range(3):
        b, e, l_ = q(77126.75 + i, 77129.0 + i), q(2238.6, 2238.75, age=9 if i == 2 else 0.5), q(55.07, 55.1)
        out = tape.block(T, [("BTC", 2, b), ("ETH", 2, e), ("LTC", 2, l_)],
                         [(single.cells(timedelta(seconds=7 - i), [b], 77128.35 + i), ""),
                          (spread.cells(timedelta(seconds=5 - i), [e, l_], -2073.36 + i / 100), "")])
        lines += out.split("\n")
    rows = [x for x in lines if x.startswith(" " * 8 + " |")]
    assert len(rows) == 7                                         # 列名只印一次 + 3 块 × 2 单
    bars = {tuple(i for i, ch in enumerate(x) if ch == "|") for x in rows}
    assert len(bars) == 1                                          # 所有单的行、列名行，竖线都在同一列
    ends = {len(x.split("|")[1]) for x in rows}
    assert len(ends) == 1                                          # 各列定宽：每行表格部分一样长
    assert "^" in lines[7] and "(old)" in lines[7]                 # 第 3 块：BTC 涨、ETH 报价旧
    assert "-  " in rows[1] or rows[1].split("|")[1].split()[3] == "-"   # 单腿买 1 份：combo 不另写


def test_rehead_when_jobs_change_and_summary():
    tape, a = Tape(), JobRow("a", [(BTC, 1)], [2])
    first = tape.block(T, [("BTC", 2, q(1.0, 1.1))], [(a.cells(timedelta(seconds=9), [q(1.0, 1.1)], 1.05), "")])
    again = tape.block(T, [("BTC", 2, q(1.0, 1.2))], [(a.cells(timedelta(seconds=8), [q(1.0, 1.2)], 1.06), "")])
    assert first.count("\n") == 2 and again.count("\n") == 1      # 单子没变：不重印列名
    s = a.summary()
    assert s["lines"] == 2 and s["limit"] == [1.05, 1.06] and s["last"] == 1.06
    assert "lim 1.05 ~ 1.06" in a.summary_text()
    more = [tape.block(T, [("BTC", 2, q(1.0, 1.2))], [(a.cells(timedelta(seconds=7), [q(1.0, 1.2)], 1.06), "")])
            for _ in range(40)]
    heads = [i for i, b in enumerate(more) if b.count("\n") == 2]
    assert heads == [18, 38]                                       # 从上次印列名起每 20 块一次，不会连印
