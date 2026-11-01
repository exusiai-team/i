"""执行端（broker/executor.py）不连网关的流程单测：用 tests/fakes.py 的假 clock / cache 走完 dry 与 paper 的一个 Job。
周末、没开网关时，改了执行端先跑这里；真网关上的行为仍要 --strategy drill / pair 确认。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from live import journal  # noqa: E402
from live.strategies.common import parse  # noqa: E402
from live.strategies.pair import Pair  # noqa: E402
from live.tests.fakes import fake_executor  # noqa: E402

BTC, ETH = parse("BTC:CRYPTO:PAXOS"), parse("ETH:CRYPTO:PAXOS")
QUOTES = {BTC: (77126.75, 77129.0), ETH: (2238.6, 2238.75)}


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "RUNS", tmp_path)
    return tmp_path


def kinds(runs):
    import json
    return [json.loads(x) for p in runs.glob("*.jsonl") for x in p.read_text(encoding="utf-8").splitlines()]


def test_dry_job_prints_quotes_and_finishes(runs, capsys):
    ex = fake_executor(Pair([BTC, ETH]), "dry", QUOTES)
    ex.on_start()
    ex.clock.run()
    out = capsys.readouterr().out
    assert ex.done == [1] and ex.finished
    assert "pair" in out and " open " in out and " close " in out
    tick = next(x for x in out.splitlines() if " tick " in x)
    assert tick.endswith("-1 BTC 77126.75/77129.00  +1 ETH 2238.60/2238.75")       # 报价真的读到了（_tick 没被遮蔽）
    rows = kinds(runs)
    dry = next(r for r in rows if r["kind"] == "dry")
    assert dry["lines"] >= 1 and dry["last"] is not None
    subs = [c for c in ex.calls if c[0] == "subscribe"]
    unsubs = [c for c in ex.calls if c[0] == "unsubscribe"]
    assert subs and unsubs and not ex.subs.n.get(BTC.key) and not ex.subs.n.get(ETH.key)      # 收工时报价都退订了
    assert not any(c[0] == "submit" for c in ex.calls)                                        # dry 不下单


def test_missing_contract_skips_job(runs):
    ex = fake_executor(Pair([BTC, ETH]), "dry", QUOTES, missing=[ETH])
    ex.on_start()
    ex.clock.run()
    skip = [r for r in kinds(runs) if r["kind"] == "skip"]
    assert ex.done == [1] and skip and skip[0]["why"] == "leg not loaded"


def test_paper_submits_combo_and_finishes_on_fill(runs):
    ex = fake_executor(Pair([BTC, ETH]), "paper", QUOTES)
    ex.on_start()
    alerts = dict(ex.clock.alerts)
    for name in ("prefetch-pair", "entry-pair"):
        ex.clock.alerts.pop(name)
        alerts[name][1](None)
    (sub,) = [c for c in ex.calls if c[0] == "submit"]
    order = sub[1]
    assert order.quantity.as_double() == 1 and "cancel-O-pair" in ex.clock.alerts
    filled = type("OrderFilled", (), {"client_order_id": order.client_order_id, "last_qty": 1})()
    ex.on_order_event(type("OrderAccepted", (), {"client_order_id": order.client_order_id})())
    ex.on_order_event(filled)
    assert not ex.working and ex.done == [1]
    assert [r["kind"] for r in kinds(runs)].count("submit") == 1
