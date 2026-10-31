"""策略插件与执行端边界的单测：策略不碰 Nautilus；IB 合约互译；IWMW 插件在真实快照上出的单与 signal 层一致；pair 插件的理想价。"""
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

IB2 = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(IB2))

from live.broker.contracts import from_ib, to_ib  # noqa: E402
from live.core.plugin import Contract, Job  # noqa: E402
from live.strategies import iwmw as plug  # noqa: E402
from live.strategies.common import parse  # noqa: E402
from live.strategies.pair import Pair  # noqa: E402
from live.tests.snapshot import ASK, BID, CALL, ET, NOW, RATE, E, K  # noqa: E402


def test_strategies_do_not_import_nautilus():
    code = ("import sys; sys.path.insert(0, '.'); import live.strategies.iwmw, live.strategies.pair, live.core.plugin; "
            "bad = [m for m in sys.modules if m.startswith(('nautilus_trader', 'ibapi', 'ib_async'))]; "
            "assert not bad, bad")
    subprocess.run([sys.executable, "-c", code], cwd=IB2, check=True)


def test_contract_roundtrip_matches_nautilus_info():
    """info["contract"] 的样子取自 2026-10-31 paper 网关实测（期权 right 回 "Put"，非期权 strike 回 0.0）。"""
    opt = Contract("OPT", "IWM", expiry=date(2026, 11, 6), strike=240.0, right="P", trading_class="IWM")
    assert to_ib(opt)["lastTradeDateOrContractMonth"] == "20261106"
    got = from_ib({"secType": "OPT", "symbol": "IWM", "strike": 240.0, "right": "Put", "lastTradeDateOrContractMonth": "20261106",
                   "tradingClass": "IWM", "exchange": "SMART", "currency": "USD"})
    assert got.key == opt.key
    stk = from_ib({"secType": "STK", "symbol": "IWM", "strike": 0.0, "right": None, "lastTradeDateOrContractMonth": "",
                   "tradingClass": "IWM", "exchange": "SMART", "currency": "USD"})
    assert stk.key == plug.UNDERLYING.key
    btc = from_ib({"secType": "CRYPTO", "symbol": "BTC", "strike": 0.0, "right": None, "lastTradeDateOrContractMonth": "",
                   "exchange": "PAXOS", "currency": "USD"})
    assert btc.key == parse("BTC:CRYPTO:PAXOS").key


def test_subs_refcount_keeps_shared_quotes():
    """skip 退订 ETH 时 stagger 还在用：不能真退；最后一个用的人退了才退。"""
    from live.broker.contracts import Subs
    eth, ltc = parse("ETH:CRYPTO:PAXOS"), parse("LTC:CRYPTO:PAXOS")
    s = Subs()
    assert s.acquire([eth]) == [eth]                   # skip 订
    assert s.acquire([eth, ltc]) == [ltc]              # stagger 再订：ETH 已在订，不重复
    assert s.release([eth]) == []                      # skip 退：stagger 还在用
    assert s.release([eth, ltc]) == [eth, ltc]         # stagger 退：真退
    assert s.release([eth]) == []                      # 多退不出错


def test_journal_echo_is_tidy():
    from live.journal import _echo
    line = _echo("pick", {"job": "pick", "btc": 77141.0, "mids": {"ETH": 2238.7250000000004}, "n": None})
    assert line == '[pick]   pick        btc=77141.0 mids={"ETH":2238.725}'
    assert _echo("chain", {"job": "bogus", "n": 0}) == "[chain]  bogus       n=0"
    assert _echo("skip", {"job": "late", "why": "entry time passed"}) == "[skip]   late        entry time passed"
    assert _echo("start", {"strategy": "drill"}) == "[start]              strategy=drill"   # 没有 job 也对齐到第 21 列
    assert len(_echo("plan", {"chain": list(range(500))})) == 300


def _chain():
    return {Contract("OPT", "IWM", expiry=E, strike=k, right="C" if c else "P", trading_class="IWM"): (b, a)
            for k, c, b, a in zip(K, CALL, BID, ASK)}


def test_iwmw_decide_on_real_snapshot(monkeypatch):
    """与 signal 层同一单：卖 276P、买 270P × 12，起挂收 0.68、一半时收 0.67。"""
    monkeypatch.setattr(plug.journal, "record", lambda *a, **k: None)
    monkeypatch.setattr(plug, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: NOW)}))
    p = plug.IWMW()
    p.today = NOW.date()
    s = next(x for x in plug.iwmw.streams_of(p.tier) if x.name == "iwm_fri2_d25_w2")
    job = Job(s.name, NOW, NOW + timedelta(minutes=30), ctx={"s": s, "E": E, "rate": RATE})
    o = p.decide(job, _chain(), [])
    assert [(c.strike, c.right, r) for c, r in o.legs] == [(276.0, "P", -1), (270.0, "P", 1)]
    assert o.qty == 12 and o.start == -0.67
    bid, ask = (0.82, 0.15), (0.86, 0.16)
    assert [o.limit(bid, ask, x) for x in (0, 0.5)] == [-0.68, -0.67]
    assert o.note(-0.67) == "x 12 = credit $804"
    assert o.note(-0.57).endswith(" FLOOR")                     # 0.85 × 0.66 = 0.561 → 收 0.57


def test_iwmw_chain_waits_for_underlying(monkeypatch):
    monkeypatch.setattr(plug.journal, "record", lambda *a, **k: None)
    p = plug.IWMW()
    s = next(x for x in plug.iwmw.streams_of(p.tier) if x.name == "iwm_fri2_d25_w2")
    job = Job(s.name, NOW, NOW, ctx={"s": s, "E": E, "rate": RATE})
    assert p.chain(job, lambda c: None) is None
    cs = p.chain(job, lambda c: (270.0, 270.02) if c == plug.UNDERLYING else None)
    puts = [c.strike for c in cs if c.right == "P"]
    assert min(puts) == 248 and max(puts) == 276 and all(c.expiry == E for c in cs)


def test_iwmw_jobs_dry_late_start(monkeypatch):
    """dry 13:44 才启动：20 秒后补出，挂单期进度仍从 13:30 起，挂到 LIMIT_TILL 的下一分钟。"""
    monkeypatch.setattr(plug.journal, "record", lambda *a, **k: None)
    monkeypatch.setattr(plug.IWMW, "_gate", lambda self, s: {"s": s, "E": E, "rate": RATE})
    monkeypatch.setattr(plug.inputs, "holidays", lambda *y: frozenset())
    now = datetime(2026, 10, 30, 13, 44, tzinfo=ET)
    p = plug.IWMW()
    (job,) = p.jobs(now, "dry")
    till = datetime.combine(now.date(), plug.iwmw.LIMIT_TILL["IWM"], ET) + timedelta(minutes=1)
    assert job.t0 == datetime.combine(now.date(), time(13, 30), ET) and job.at == now + plug.STREAM_DELAY and job.till == till
    assert p.jobs(now, "paper")[0].at < now                    # paper 不补：执行端按"开仓时刻已过"跳过


REPLAY = IB2 / "live" / "runs" / "2026-10-30.jsonl"


@pytest.mark.skipif(not REPLAY.exists(), reason="本机没有 2026-10-30 的实盘流水（runs/ 不入库）")
def test_iwmw_replays_real_journal(monkeypatch):
    """把 2026-10-30 实盘流水里每次 plan 的输入（链、持仓、权益、张数上限）重放进插件，出的单与当时逐笔相同。"""
    import json
    monkeypatch.setattr(plug.journal, "record", lambda *a, **k: None)
    plans = [r for x in REPLAY.read_text(encoding="utf-8").splitlines() if x.strip() and (r := json.loads(x))["kind"] == "plan"]
    assert plans
    for r in plans:
        now, P = datetime.fromisoformat(r["ts"]), r["plan"]
        E_ = date.fromisoformat(P["E"])
        monkeypatch.setattr(plug, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None, n=now: n)}))
        p = plug.IWMW(equity=r["equity"], qty=P["caps"].get("manual"))
        p.today = now.date()
        s = next(x for x in plug.iwmw.streams_of(p.tier) if x.name == r["stream"])
        ch = r["chain"]
        quotes = {Contract("OPT", "IWM", expiry=E_, strike=k, right="C" if c else "P", trading_class="IWM"): (b, a)
                  for k, c, b, a in zip(ch["K"], ch["call"], ch["bid"], ch["ask"])}
        held = [(Contract("OPT", "IWM", expiry=date.fromisoformat(e), strike=k, right=rt), n) for e, k, rt, n in r["held"]]
        o = p.decide(Job(s.name, now, now, ctx={"s": s, "E": E_, "rate": r["rate"]}), quotes, held)
        got = None if o is None else ([(c.strike, x) for c, x in o.legs], o.qty, o.start)
        assert got == (None if not P["ok"] else ([(P["short"], -1), (P["long"], 1)], P["qty"], P["limit"])), r["ts"]


def test_pair_limit_walks_mid_to_natural():
    p = Pair([parse("AAA:STK:SMART"), parse("BBB:STK:SMART")])
    o = p.decide(None, {}, [])
    bid, ask = (10.0, 2.0), (10.2, 2.1)                         # 卖 AAA、买 BBB：中间价 −8.05，对手价 −7.9
    assert o.limit(bid, ask, 0) == -8.05 and o.limit(bid, ask, 1) == pytest.approx(-7.93)
    assert o.limit((0.0, 2.0), ask, 0) is None
    assert p.modes == ("dry",)
