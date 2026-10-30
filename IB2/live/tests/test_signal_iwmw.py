"""live.signal.iwmw 的单测。链快照是 2026-10-30 12:20 美东 paper 网关上 IWM 11/03 到期的真实报价（那次 1 组真单的输入）。"""
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from live.signal import iwmw  # noqa: E402

ET = ZoneInfo("America/New_York")
H = frozenset({date(2026, 11, 26), date(2026, 12, 25)})
K = [260.0, 261.0, 262.0, 263.0, 264.0, 265.0, 266.0, 267.0, 268.0, 269.0, 270.0, 271.0, 272.0, 273.0, 273.0, 274.0, 274.0,
     275.0, 275.0, 276.0, 276.0, 277.0, 277.0, 278.0, 278.0, 279.0, 279.0, 280.0, 280.0, 281.0, 281.0, 282.0, 282.0, 283.0,
     283.0, 284.0, 284.0, 285.0, 285.0]
CALL = [False] * 13 + [True, False] * 13
BID = [0.03, 0.03, 0.03, 0.04, 0.04, 0.05, 0.06, 0.07, 0.09, 0.11, 0.15, 0.19, 0.26, 6.55, 0.35, 5.67, 0.45, 4.83, 0.61,
       4.04, 0.82, 3.31, 0.0, 2.69, 1.42, 2.07, 0.0, 1.56, 2.31, 1.17, 2.88, 0.81, 3.49, 0.55, 4.3, 0.37, 5.1, 0.24, 5.89]
ASK = [0.04, 0.04, 0.04, 0.05, 0.05, 0.06, 0.07, 0.08, 0.1, 0.13, 0.16, 0.21, 0.27, 6.66, 0.36, 5.76, 0.47, 4.91, 0.64,
       4.12, 0.86, 3.38, 0.0, 2.76, 1.46, 2.11, 0.0, 1.6, 2.37, 1.2, 2.95, 0.84, 3.57, 0.58, 4.38, 0.39, 5.2, 0.25, 6.03]
NOW = datetime(2026, 10, 30, 12, 20, 49, tzinfo=ET)
E = date(2026, 11, 3)
RATE = 0.03998


@pytest.fixture
def tier():
    return iwmw.tier_of("IWMWG60")


def stream(tier, name):
    return next(s for s in iwmw.streams_of(tier) if s.name == name)


def test_expiry_normal_and_holiday(tier):
    fri = stream(tier, "iwm_fri2_d25_w2")
    assert iwmw.expiry(fri, date(2026, 10, 30), H) == E
    assert iwmw.expiry(fri, date(2026, 10, 30), H | {date(2026, 11, 2)}) is None      # 周一休市：跨度 5 天 > 4
    mon = stream(tier, "iwm_mon1_d25_w2")
    assert iwmw.expiry(mon, date(2026, 11, 2), H) == E
    assert iwmw.prev_trading_day(date(2026, 11, 2), H) == date(2026, 10, 30)


def test_gate_friday_uses_rv_only(tier):
    fri = stream(tier, "iwm_fri2_d25_w2")
    assert iwmw.gate(fri, tier, NOW.date(), E, 0.13, vix=99.0, vix3m=1.0)              # 周五只看 RV60，VIX 不管
    assert not iwmw.gate(fri, tier, NOW.date(), E, 0.26, vix=15.0, vix3m=20.0)
    assert not iwmw.gate(fri, tier, NOW.date(), E, None, vix=15.0, vix3m=20.0)
    mon = stream(tier, "iwm_mon1_d25_w2")
    assert iwmw.gate(mon, tier, date(2026, 11, 2), E, None, vix=29.0, vix3m=None)
    assert not iwmw.gate(mon, tier, date(2026, 11, 2), E, None, vix=31.0, vix3m=None)


def test_book_terms():
    assert iwmw.book_terms([]) == ([], 0.0)
    book, inplay = iwmw.book_terms([(E, 276.0, "P", -1), (E, 270.0, "P", 1)])
    assert len(book) == 2 and inplay == pytest.approx(600.0)


def test_plan_on_real_snapshot(tier):
    """与当时实盘出的目标单一致：卖 276P、买 270P，对手价收 0.66、限价收 0.67，张数被尾部预算卡在 12。"""
    p = iwmw.plan(stream(tier, "iwm_fri2_d25_w2"), tier, NOW, E, K, CALL, BID, ASK, RATE, 25_000, [], 0.0)
    assert p.ok
    assert (p.short, p.long) == (276.0, 270.0)
    assert p.net == pytest.approx(-0.66) and p.limit == -0.67
    assert p.risk == pytest.approx(534.0)
    assert p.caps == {"weight": 22, "inplay": 46, "tail": 12} and p.qty == 12


def test_plan_tail_budget_shrinks_with_book(tier):
    """账上已有同到期的价差：尾部预算与在场亏损都要扣掉它。"""
    s = stream(tier, "iwm_fri2_d25_w2")
    book, inplay = iwmw.book_terms([(E, 276.0, "P", -10), (E, 270.0, "P", 10)])
    p = iwmw.plan(s, tier, NOW, E, K, CALL, BID, ASK, RATE, 25_000, book, inplay)
    assert p.caps["tail"] < 12 and p.caps["inplay"] == 35             # floor((25000 − 10 × 600) / 534)
    assert p.qty == min(p.caps.values())


def test_work_k_ramp():
    assert [iwmw.work_k(x) for x in (-1, 0, 0.25, 0.5, 0.75, 1, 2)] == [0.0, 0.0, 0.25, 0.5, 0.625, 0.75, 0.75]


def test_work_limit_walks_from_mid_to_natural(tier):
    """276P 0.82 / 0.86、270P 0.15 / 0.16：中间价收 0.685、对手价收 0.66。起挂收 0.68，一半时收 0.67（= 回测限价），期满前收 0.66。"""
    p = iwmw.plan(stream(tier, "iwm_fri2_d25_w2"), tier, NOW, E, K, CALL, BID, ASK, RATE, 25_000, [], 0.0)
    bid, ask = (0.82, 0.15), (0.86, 0.16)
    assert [iwmw.work_limit(p, bid, ask, x) for x in (0, 0.5, 1)] == [-0.68, -0.67, -0.66]


def test_work_limit_follows_quotes_and_floor(tier):
    p = iwmw.plan(stream(tier, "iwm_fri2_d25_w2"), tier, NOW, E, K, CALL, BID, ASK, RATE, 25_000, [], 0.0)
    assert iwmw.work_limit(p, (1.02, 0.20), (1.06, 0.21), 0) == -0.83     # IWM 跌、价差变贵：跟着多收
    assert iwmw.work_limit(p, (0.40, 0.05), (0.44, 0.06), 1) == -0.57     # IWM 涨：夹在 0.85 × 0.66 = 0.561 → 收 0.57
    assert iwmw.work_limit(p, (0.0, 0.05), (0.0, 0.06), 0) is None        # 短腿没报价


def test_work_quote_line(tier):
    """live.quote 打印的一行：对手价收 0.66、中间价收 0.685，一半时 k = 0.5、理想限价 = work_limit。"""
    p = iwmw.plan(stream(tier, "iwm_fri2_d25_w2"), tier, NOW, E, K, CALL, BID, ASK, RATE, 25_000, [], 0.0)
    q = iwmw.work_quote(p, (0.82, 0.15), (0.86, 0.16), 0.5)
    assert q["nat"] == pytest.approx(-0.66) and q["mid"] == pytest.approx(-0.685)
    assert q["k"] == 0.5 and q["limit"] == -0.67
    assert iwmw.work_quote(p, (0.0, 0.05), (0.0, 0.06), 0) is None


def test_plan_rejects_without_quotes(tier):
    s = stream(tier, "iwm_fri2_d25_w2")
    p = iwmw.plan(s, tier, NOW, E, K, CALL, [0.0] * len(K), [0.0] * len(K), RATE, 25_000, [], 0.0)
    assert not p.ok and p.why == "no forward"
