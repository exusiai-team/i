"""台账不变量（计划 §11「随实现必验」）。PYTHONUTF8=1 .venv/Scripts/python.exe -B test_accounting.py"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

import common as C
import ledger as L
import me_signals as SG

C.block_network()


def fake_panel(n=300, tickers=("SPY", "QQQ", "TLT", "GLD", "XLE", "IWM"), seed=1):
    rng = np.random.default_rng(seed)
    P = SG.Panel.__new__(SG.Panel)
    P.tickers = tickers
    d0 = date(2020, 1, 6)
    P.dates = [d0 + timedelta(days=k + 2 * (k // 5)) for k in range(n)]     # 周一到周五
    P.ix = {d: i for i, d in enumerate(P.dates)}
    r = rng.normal(0.0004, 0.01, (n, len(tickers)))
    P.close = 100 * np.cumprod(1 + r, axis=0)
    P.open = P.close * (1 + rng.normal(0, 0.002, P.close.shape))
    P.adj = P.close.copy()
    P.div = [dict() for _ in tickers]
    return P


def test_dividend_value_invariant():
    """除息日价格恰好下跌 D、其余不变：持股权益不变（现金 + 市值）。"""
    P = fake_panel(260)
    j = 0
    P.close[:, :] = 100.0
    P.open[:, :] = 100.0
    ex = P.dates[210]
    P.close[210:, j] = 98.0
    P.open[210:, j] = 98.0
    P.div[j] = {ex: 2.0}

    class Hold:
        name, kind = "hold", "x"

        def orders(self, i, budget, shares):
            return {} if shares else {0: 50}

        def filled(self, *a):
            pass

        def rejected(self, *a):
            pass

    res = L.run(P, P.dates[200:230], 10_000, [(Hold(), 1.0)], L.Costs(0.0, 0.0))
    L.reconcile(res)
    e = res.equity
    k = P.dates[200:230].index(ex)
    assert abs(e[k] - e[k - 1]) < 1e-9, (e[k - 1], e[k])
    assert abs(res.rows[k]["div"] - 100.0) < 1e-9


def test_cash_never_negative_and_integer():
    P = fake_panel(600)
    mods = [(L.M1(P, 126), 0.5), (L.M3(P, 1.0), 0.5)]
    res = L.run(P, P.dates[260:], 25_000, mods, L.STRESS)
    L.reconcile(res)
    assert min(r["cash"] for r in res.rows) >= -1e-9
    assert all(float(n).is_integer() for _, _, _, n, _, _ in res.fills)
    # 每个模块市值不超过（份额 × 权益）太多：允许价格漂移，但下单只按 0.95 × 预算
    flows = sum(r["etf_pnl"] for r in res.rows)
    assert abs(res.equity[-1] - 25_000 - flows) < 1e-6 * 25_000


def test_rejected_unaffordable_order_no_fill():
    P = fake_panel(300)

    class Greedy:
        name, kind = "greedy", "x"

        def __init__(self):
            self.rej = 0

        def orders(self, i, budget, shares):
            return {0: int(budget / P.close[i, 0] * 3)}          # 3 倍预算：必须拒单

        def filled(self, *a):
            raise AssertionError("不应成交")

        def rejected(self, *a):
            self.rej += 1

    g = Greedy()
    res = L.run(P, P.dates[10:20], 10_000, [(g, 1.0)], L.BASE)
    assert g.rej == 9 and not res.fills and len(res.rejects) == 9
    assert all(abs(e - 10_000) < 1e-9 for e in res.equity)


def test_missing_open_rejects():
    P = fake_panel(300)
    P.open[15, 0] = np.nan

    class Once:
        name, kind = "once", "x"

        def orders(self, i, budget, shares):
            return {0: 1} if i == 14 else {}

        def filled(self, *a):
            raise AssertionError("缺开盘价不应成交")

        def rejected(self, *a):
            pass

    res = L.run(P, P.dates[10:20], 10_000, [(Once(), 1.0)], L.BASE)
    assert len(res.rejects) == 1 and not res.fills


def test_future_perturbation_does_not_change_past_signals():
    real =SG.Panel(("SPY", "QQQ", "TLT", "GLD", "XLE", "IWM"), date(2015, 1, 1), date(2020, 12, 31))
    cut = real.ix[date(2019, 12, 31)] if date(2019, 12, 31) in real.ix else 1250
    import copy
    pert = copy.copy(real)
    pert.adj = real.adj.copy()
    pert.adj[cut + 1:] *= np.random.default_rng(0).uniform(0.5, 1.5, pert.adj[cut + 1:].shape)
    sub = lambda X: type("S", (), {"tickers": SG.M1_UNIVERSE, "adj": X.adj[:, :5]})()
    sub3 = lambda X: type("S", (), {"tickers": SG.M3_UNIVERSE, "adj": X.adj[:, [0, 1, 5]]})()
    for i in range(300, cut + 1):
        a, b = SG.m1_weights(sub(real), i, 126), SG.m1_weights(sub(pert), i, 126)
        assert (a is None and b is None) or np.array_equal(a, b)
        assert SG.m3_signal(sub3(real), i, 1.5) == SG.m3_signal(sub3(pert), i, 1.5)


def test_m3_holding_rule():
    """入场日算第 1 个完整交易日；3 天后下一开盘退出（无提前信号时）。"""
    P = fake_panel(400, tickers=("SPY", "QQQ", "IWM"))
    P.adj[:, :] = np.linspace(100, 200, 400)[:, None]           # 平稳上行
    P.adj[300, 0] = P.adj[299, 0] * 0.9                            # SPY 急跌
    P.adj[301:, 0] = P.adj[300, 0] * 0.99                          # 之后收盘都低于 5 日均价 → 不提前退出
    P.close = P.adj.copy()
    P.open = P.adj.copy()
    m = L.M3(P, 1.5)
    res = L.run(P, P.dates[250:320], 100_000, [(m, 1.0)], L.BASE)
    buys = [f for f in res.fills if f[3] > 0]
    sells = [f for f in res.fills if f[3] < 0]
    assert buys[0][0] == P.dates[301] and sells[0][0] == P.dates[304], (buys, sells)


def test_zero_module_matches_accounting():
    import run_research as R
    cx = R.ctx()
    P = SG.Panel(R.TICKERS, date(2022, 1, 1), C.CAL_END)
    for cond in (("B4", "readme", 0.5, 25000), ("B4X", "patched", 1.0, 1_000_000)):
        spec = R.b4spec(cx, *cond[:3])
        res = L.run(P, cx.cal, cond[3], (), L.COSTS_FOR_SLIP[cond[2]], spec)
        ref = cx.run(*cond)["eq"]["equity"].to_numpy()
        assert np.array_equal(res.equity, ref)
        # 空模块（份额 0）也不改变结果
        mods = [(L.M1(P, 126), 0.0)]
        res2 = L.run(P, cx.cal, cond[3], mods, L.COSTS_FOR_SLIP[cond[2]], spec)
        assert np.array_equal(res2.equity, ref)


if __name__ == "__main__":
    import sys
    n = 0
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            n += 1
            print("ok", k)
    print(n, "tests passed")
    sys.exit(0)
