"""b2_ladder_research 自测（无 pytest 依赖，直接 python test_run.py；函数也可被 pytest 收集）。

覆盖：baseline 缓存与 g01 .20/4% 面板的结构/费用路径一致；baseline 逐日权益 = 独立重放 = 父代理 reference；
连续 risk/Delta 残差；净 Delta 逐条腿来自 _enriched 的真实 Greeks（不是面板 dS，也不是目标 Δ）；替换结构分类
（identity / two_tier）与腿对得上合约；缺数据 / 奇异 / 负权重回退且原交易逐字保留、reason 点名缺哪条腿；
输入 Trade 与共享面板不变；改变未来 pnl 不影响入场选择与权重；压力公式边界（worst/best/百分比）；guard 一致性；
整数偏差与费用两套口径；results.json 结构；运行日志；禁网。
用法：.venv/Scripts/python.exe IB2/sellput/explore/opt/b2_ladder_research/test_run.py [--full]
      --full 额外重跑整条 run.run() 到临时目录并逐行比对结果（确定性）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402

_ENV = None


def env() -> R.Env:
    global _ENV
    if _ENV is None:
        _ENV = R.Env(R.DEFAULT_ROOT)
        _ENV.fomc_patch(True)      # 与 run.run() 同口径（进程内补 2023-06-14）
    return _ENV


def baseline_bundle(slip: float):
    """与 run.run() 同一路径的 baseline 取数：固定日历 + 补 2023-06-14 的 B2 流。"""
    e = env()
    e.fomc_patch(False)
    base0 = R.load_all(e, slip)
    cal = R.calendar_of([x for ts in base0.values() for x in ts])
    e.fomc_patch(True)
    base = R.load_all(e, slip)
    trades, cov = R.build_case(e, "baseline", slip, base, e.leg_delta(), R.load_panel(e, slip))
    return e, base, trades, cov, cal


def replay_legacy(trades, cal, capital: float, risk_frac: float = 0.1):
    """独立重放 bt.portfolio 的 legacy 口径（整数张、max_util=1、无利息），用作账本对照。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    opened, rows, done = [], [], []
    for t in cal:
        pnl = 0.0
        keep = []
        for tr, u, k in opened:
            while k < len(tr.dates) and tr.dates[k] <= t:
                pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        opened = keep
        used = sum(u * tr.risk for tr, u, _ in opened)
        for tr in by_t0.get(t, []):
            u = np.floor(risk_frac * tr.info["w"] * eq / tr.risk)
            room = eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if u <= 0:
                continue
            pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                opened.append((tr, u, 1))
        eq += pnl
        rows.append((t, eq / capital))
    return pl.DataFrame(rows, schema={"date": pl.Date, "equity": pl.Float64}, orient="row"), done


def trade_signature(x):
    return (x.t0, x.legs[0].exp, tuple((lg.right, lg.strike, lg.qty) for lg in x.legs),
            x.cost0, x.risk, tuple(x.dates), x.exit,
            None if x.pnl is None else hashlib.sha256(np.asarray(x.pnl, float).tobytes()).hexdigest())


def panel_digest(p) -> str:
    h = hashlib.sha256()
    for a in ("m", "h", "dS", "iv", "F"):
        h.update(np.asarray(p[a], float).tobytes())
    h.update(str(float(p["final"])).encode())
    return h.hexdigest()


def fake_spread(Ks, Kl, E, t0, dates, credit=10.0) -> dict:
    return dict(Ks=float(Ks), Kl=float(Kl), E=E, t0=t0, dates=list(dates), F=np.array([100.0]),
                m=np.array([-float(credit)]), h=np.array([0.0]), dS=np.array([0.2]),
                final=0.0, fee=1.3, pnl=np.array([-float(credit) - 1.3, float(credit)]))


# ------------------------------------------------------------------ 测试

def test_network_blocked():
    assert socket.socket.connect is R._deny and socket.socket.connect_ex is R._deny


def test_panel_matches_cache():
    e = env()
    panels = {sl: R.load_panel(e, sl) for sl in R.SLIPS}
    for slip in R.SLIPS:
        for name in R.TARGETS:
            s = e.strategy.STREAMS[name]
            sp = e.strategy.backtest_spec(s)
            gate = e.final.ENTRY[sp["entry"]]
            sig = e.sig()
            cached = e.cached_trades(sp["cfg"], slip)
            same_wd = [x for x in cached if x.t0.weekday() == s.weekday]
            pan = panels[slip][(s.weekday, s.h, s.delta, s.width)]
            assert {x.t0 for x in same_wd} == set(pan), name       # g01 面板无入场门槛，逐笔对齐整个星期几
            for x in same_wd:
                p = pan[x.t0]
                assert x.legs[0].exp == p["E"] and x.legs[1].exp == p["E"]
                assert (x.legs[0].strike, x.legs[1].strike) == (float(p["Ks"]), float(p["Kl"]))
                assert abs(x.cost0 - (float(p["m"][0]) + slip * float(p["h"][0]))) < 1e-9
                assert abs(x.risk - R.spread_risk(p, slip)) < 1e-9
                assert list(x.dates) == list(p["dates"]) + [p["E"]] and x.exit == "expiry"
                assert np.max(np.abs(np.asarray(x.pnl) - np.asarray(p["pnl"]))) < 1e-9
            traded = [(x, pan[x.t0]) for x in cached
                      if (r := sig.get(x.t0)) is not None and gate(r)]     # 实际入场的子集
            assert traded and {x.t0 for x, _ in traded} <= set(pan)


def test_baseline_matches_portfolio_and_reference():
    e, base, trades, cov, cal = baseline_bundle(0.5)
    assert cal[0].isoformat() == "2023-06-01" and cal[-1].isoformat() == "2026-09-23"
    assert sum(1 for c in cov if c["stream"] in R.TARGETS) == sum(len(base[n]) for n in R.TARGETS)
    ref_daily = e.opt / "b2_acceptance/reference_daily.parquet"
    ref_json = e.opt / "b2_acceptance/reference_results.json"
    for capital in R.CAPITALS:
        eq, done = R.simulate(e, trades, cal, capital)
        mine, my_done = replay_legacy(trades, cal, capital)
        assert len(done) == len(my_done)
        assert all(a[0] is b[0] and a[1] == b[1] for a, b in zip(done, my_done))
        assert float((eq["equity"] - mine["equity"]).abs().max()) < 1e-12
        assert eq.height == 688      # 固定 B2 日历 2023-06-01 → 2026-09-23
        if ref_daily.exists() and ref_json.exists():
            rq = pl.read_parquet(ref_daily).filter(
                (pl.col("capital") == capital) & (pl.col("slip") == 0.5))
            assert rq.height == eq.height
            assert float((rq["equity"].to_numpy() - eq["equity"].to_numpy()).max()) < 1e-12
            ref = json.loads(ref_json.read_text(encoding="utf-8"))
            row = next(r for r in ref["results"] if r["capital"] == capital and r["slip"] == 0.5)
            m = R.metrics(e, eq, e.local_daily("SPY").select("date"))
            assert abs(m["cagr"] - row["cagr"]) < 1e-12 and abs(m["dd"] - row["dd"]) < 1e-12
            assert abs(m["sharpe_full"] - row["sharpe_full"]) < 1e-12


def test_continuous_residuals():
    e = env()
    panel, dlt = R.load_panel(e), e.leg_delta()
    n_ok = n_bad = 0
    for name in R.TARGETS:
        s = e.strategy.STREAMS[name]
        for t0, p20 in sorted(panel[(s.weekday, s.h, 0.20, 0.04)].items()):
            p15 = panel[(s.weekday, s.h, 0.15, 0.04)].get(t0)
            p30 = panel[(s.weekday, s.h, 0.30, 0.04)].get(t0)
            sol = R.solve_entry(p20, p15, p30, dlt, 0.5)
            if not sol.ok:
                n_bad += 1
                if sol.reason.startswith("missing_delta:"):
                    tags = sol.reason.split(":", 1)[1].split("+")
                    assert set(tags) <= {"s15", "l15", "s30", "l30", "s20", "l20"} and tags
                else:
                    assert sol.reason in ("singular", "negative_weights", "missing_ladder_panel",
                                          "expiry_mismatch", "nonfinite_or_nonpositive", "missing_original_panel")
                continue
            n_ok += 1
            assert sol.w15 >= 0 and sol.w30 >= 0
            assert abs(sol.residual_risk) < 1e-9 * sol.risk20 and abs(sol.residual_delta) < 1e-12
            assert sol.risk20 > 0 and sol.d20 > 0 and sol.d15 > 0 and sol.d30 > 0
    assert n_ok >= 100 and n_bad >= 100, (n_ok, n_bad)   # 真实缓存：约 40% 可解、其余因缺翼 Greeks 回退


def test_fallback_missing_and_infeasible():
    e = env()
    panel, dlt = R.load_panel(e), e.leg_delta()
    base = R.load_all(e, 0.5)
    # 1) 真实缺数据：找一条翼 delta 缺失的入场，build_case 必须逐字保留原交易
    miss = None
    for name in R.TARGETS:
        s = e.strategy.STREAMS[name]
        for x in base[name]:
            p20 = panel[(s.weekday, s.h, 0.20, 0.04)].get(x.t0)
            p15 = panel[(s.weekday, s.h, 0.15, 0.04)].get(x.t0)
            p30 = panel[(s.weekday, s.h, 0.30, 0.04)].get(x.t0)
            if p15 is None or p30 is None:
                continue
            sol = R.solve_entry(p20, p15, p30, dlt, 0.5)
            if not sol.ok and sol.reason.startswith("missing_delta"):
                miss = (name, x, sol.reason, p20, p15, p30)
                break
        if miss:
            break
    assert miss is not None, "真实缓存里应存在翼 delta 缺失的入场（免费档 EOD 无 greeks）"
    name, x, reason, p20, p15, p30 = miss
    trades, cov = R.build_case(e, "ladder_match", 0.5, {name: [x]}, dlt, panel)
    assert trades[0] is x and trade_signature(trades[0]) == trade_signature(x)
    assert cov[0]["used"] == "original" and cov[0]["reason"] == reason
    assert cov[0]["ladder_kind"] is None and cov[0]["stress_worst_extra"] is None
    assert np.isnan(cov[0]["w15"]) and np.isnan(cov[0]["w30"])   # 未求解：权重是 nan 而非 None
    strikes = {"s15": p15["Ks"], "l15": p15["Kl"], "s30": p30["Ks"], "l30": p30["Kl"],
               "s20": p20["Ks"], "l20": p20["Kl"]}
    named = set(reason.split(":", 1)[1].split("+"))
    assert named and named <= set(strikes), reason
    for tag in named:                                  # reason 点名的腿必须真的缺 delta
        rec = dlt.get((x.t0, p20["E"], "P", float(strikes[tag])))
        assert rec is None or rec[0] is None, (tag, reason)
    assert all(tag.startswith("l") for tag in named)    # 缺的是长翼：短腿由 by_delta 选出，必有真实 delta
    assert dlt[(x.t0, p20["E"], "P", float(p20["Ks"]))][0] is not None
    # 2) 合成奇异（同 risk、同净 Delta → det=0）与 3) 合成负权重
    dates = list(x.dates)
    f15, f30 = fake_spread(100, 96, x.legs[0].exp, x.t0, dates), fake_spread(102, 98, x.legs[0].exp, x.t0, dates)
    f20 = fake_spread(float(x.legs[0].strike), float(x.legs[1].strike), x.legs[0].exp, x.t0, dates, credit=20.0)
    fd = {(x.t0, f20["E"], "P", 100.0): (-0.10, 0.0), (x.t0, f20["E"], "P", 96.0): (0.0, 0.0),
          (x.t0, f20["E"], "P", 102.0): (-0.10, 0.0), (x.t0, f20["E"], "P", 98.0): (0.0, 0.0),
          (x.t0, f20["E"], "P", float(f20["Ks"])): (-0.20, 0.0), (x.t0, f20["E"], "P", float(f20["Kl"])): (0.0, 0.0)}
    singular = R.solve_entry(f20, f15, f30, fd, 0.5)
    assert singular.reason == "singular", singular
    fd2 = dict(fd)
    fd2[(x.t0, f20["E"], "P", 100.0)] = (-0.05, 0.0)
    fd2[(x.t0, f20["E"], "P", 102.0)] = (-0.10, 0.0)
    fd2[(x.t0, f20["E"], "P", float(f20["Ks"]))] = (-0.30, 0.0)
    neg = R.solve_entry(f20, f15, f30, fd2, 0.5)
    assert neg.reason == "negative_weights" and (neg.w15 < 0 or neg.w30 < 0), neg
    # 4) 缺面板 / 到期不一致
    assert R.solve_entry(None, f15, f30, fd, 0.5).reason == "missing_original_panel"
    assert R.solve_entry(f20, None, f30, fd, 0.5).reason == "missing_ladder_panel"
    other = fake_spread(100, 96, x.legs[0].exp + timedelta(days=1), x.t0, dates)
    assert R.solve_entry(f20, other, f30, fd, 0.5).reason == "expiry_mismatch"


def test_input_trades_and_panel_unchanged():
    e = env()
    panels, dlt = {sl: R.load_panel(e, sl) for sl in R.SLIPS}, e.leg_delta()
    before_panel = {k: {t: panel_digest(p) for t, p in v.items()} for k, v in panels[0.5].items()}
    for slip in R.SLIPS:
        base = R.load_all(e, slip)
        before = {n: [trade_signature(x) for x in ts] for n, ts in base.items()}
        for case in R.CASES:
            trades, _ = R.build_case(e, case, slip, base, dlt, panels[slip])
            for n, ts in base.items():
                got = [t for t in trades if t.info.get("stream") == n]
                assert len(got) == len(ts)
                for t, orig in zip(got, ts):
                    if t is orig:
                        assert trade_signature(t) == trade_signature(orig)
                    else:      # 分层替换：只在目标流、风险必须相等、原对象未被改动
                        assert n in R.TARGETS and abs(t.risk - orig.risk) < 1e-6
                        assert trade_signature(orig) in before[n]
            R.simulate(e, trades, R.calendar_of([x for ts in base.values() for x in ts]), 25_000)
        again = R.load_all(e, slip)
        assert {n: [trade_signature(x) for x in ts] for n, ts in again.items()} == before
    after_panel = {k: {t: panel_digest(p) for t, p in v.items()} for k, v in panels[0.5].items()}
    assert before_panel == after_panel


def test_future_path_does_not_change_entry_or_weights():
    e = env()
    panel, dlt = R.load_panel(e), e.leg_delta()
    base = R.load_all(e, 0.5)
    name = "iwm_fri1_w4"
    s = e.strategy.STREAMS[name]
    keys = [(s.weekday, s.h, dl, 0.04) for dl in (0.15, 0.20, 0.30)]

    def solved(x):
        return R.solve_entry(panel[keys[1]].get(x.t0), panel[keys[0]].get(x.t0), panel[keys[2]].get(x.t0), dlt, 0.5)
    x = next(x for x in base[name] if (z := solved(x)).ok and z.w15 > 0 and z.w30 > 0)   # 真两档，四条腿
    t0 = x.t0
    p20, p15, p30 = panel[keys[1]][t0], panel[keys[0]][t0], panel[keys[2]][t0]   # keys 顺序是 .15/.20/.30
    sol = R.solve_entry(p20, p15, p30, dlt, 0.5)
    kind = R.ladder_kind(sol, p20, p15, p30)
    tr = R.ladder_trade(e, name, x, p20, p15, p30, sol, 0.5, kind)
    # 只改未来：到期结算 final 与未来盘口数组（数组深拷，避免污染 g_lib 缓存）
    mutated = {}
    for k in keys:
        q = dict(panel[k][t0])
        q["final"] = float(panel[k][t0]["final"]) - 500.0
        for a in ("m", "h", "dS", "iv", "F"):
            q[a] = np.array(panel[k][t0][a], dtype=float, copy=True)
            if len(q[a]) > 1:
                q[a][1:] = -999.0 if a != "F" else 1.0
        mutated[k] = R.add_pnl({t0: q})[t0]
    sol2 = R.solve_entry(mutated[keys[1]], mutated[keys[0]], mutated[keys[2]], dlt, 0.5)
    sol2 = R.solve_entry(mutated[keys[1]], mutated[keys[0]], mutated[keys[2]], dlt, 0.5)
    kind2 = R.ladder_kind(sol2, mutated[keys[1]], mutated[keys[0]], mutated[keys[2]])
    tr2 = R.ladder_trade(e, name, x, mutated[keys[1]], mutated[keys[0]], mutated[keys[2]], sol2, 0.5, kind2)
    assert kind == "two_tier" and kind2 == kind and len(tr.legs) == len(tr2.legs) == 4
    assert (sol2.w15, sol2.w30) == (sol.w15, sol.w30)
    assert (sol2.risk15, sol2.risk30, sol2.risk20) == (sol.risk15, sol.risk30, sol.risk20)
    assert (sol2.d15, sol2.d30, sol2.d20) == (sol.d15, sol.d30, sol.d20)
    assert tr2.cost0 == tr.cost0 and tr2.risk == tr.risk and tr2.dates == tr.dates
    assert tr2.pnl[0] == tr.pnl[0] and tr2.pnl[-1] != tr.pnl[-1]
    assert not np.isnan(panel[keys[1]][t0]["m"]).any() and float(panel[keys[0]][t0]["m"][-1]) > -1e6


def test_stress_formula_boundaries():
    e = env()
    panel, dlt = R.load_panel(e), e.leg_delta()
    base = R.load_all(e, 0.5)
    tested = 0
    for name in R.TARGETS:
        s = e.strategy.STREAMS[name]
        for x in base[name]:
            p20 = panel[(s.weekday, s.h, 0.20, 0.04)].get(x.t0)
            p15 = panel[(s.weekday, s.h, 0.15, 0.04)].get(x.t0)
            p30 = panel[(s.weekday, s.h, 0.30, 0.04)].get(x.t0)
            sol = R.solve_entry(p20, p15, p30, dlt, 0.5)
            if not sol.ok:
                continue
            st = R.stress_drops(p20, p15, p30, sol.w15, sol.w30, 0.5)
            F = st["F"]
            c20 = float(p20["m"][0]) + 0.5 * float(p20["h"][0])
            c15 = float(p15["m"][0]) + 0.5 * float(p15["h"][0])
            c30 = float(p30["m"][0]) + 0.5 * float(p30["h"][0])
            # x=0（S=F）：两结构都等于收到权利金（最大收益 = −cost0）
            assert abs(R.expiry_pnl(p20, F, 0.5) - (-c20)) < 1e-9
            lad0 = sol.w15 * R.expiry_pnl(p15, F, 0.5) + sol.w30 * R.expiry_pnl(p30, F, 0.5)
            assert abs(lad0 - (-(sol.w15 * c15 + sol.w30 * c30))) < 1e-9
            # 极端下跌：两结构都到 −risk（分层与原件同 risk）
            deep = R.expiry_pnl(p20, F * 0.5, 0.5)
            lad_deep = sol.w15 * R.expiry_pnl(p15, F * 0.5, 0.5) + sol.w30 * R.expiry_pnl(p30, F * 0.5, 0.5)
            assert abs(deep + sol.risk20) < 1e-9 and abs(lad_deep + sol.risk20) < 1e-6
            # 单调性 / guard 语义
            seq = [z["orig_pnl"] for z in st["rows"]]
            assert all(seq[i] >= seq[i + 1] - 1e-9 for i in range(len(seq) - 1))
            extra = [z["extra"] for z in st["rows"]]
            assert (min(extra) < -R.GUARD_TOL) == any(z["extra"] < -R.GUARD_TOL for z in st["rows"])
            # worst_extra = 最差（最小）那一档，best_extra = 最好那一档；guard 用逐档判定，不用汇总值
            assert abs(st["worst_extra"] - min(extra)) < 1e-15 and abs(st["best_extra"] - max(extra)) < 1e-15
            assert st["worst_extra"] <= st["best_extra"]
            assert abs(st["worst_drop"] - min(st["rows"], key=lambda z: z["extra"])["drop"]) < 1e-15
            assert abs(st["best_drop"] - max(st["rows"], key=lambda z: z["extra"])["drop"]) < 1e-15
            assert abs(st["risk20"] - R.spread_risk(p20, 0.5)) < 1e-9
            assert all(abs(z["extra_pct"] - z["extra"] / st["risk20"]) < 1e-12 for z in st["rows"])
            assert abs(st["rows"][0]["drop"] - 0.02) < 1e-12 and abs(st["rows"][-1]["drop"] - 0.12) < 1e-12
            tested += 1
    assert tested >= 30, tested


def test_guard_case_consistency():
    e = env()
    panels, dlt = {sl: R.load_panel(e, sl) for sl in R.SLIPS}, e.leg_delta()
    for slip in R.SLIPS:
        panel = panels[slip]
        base = R.load_all(e, slip)
        _, cov = R.build_case(e, "ladder_guard", slip, base, dlt, panel)
        for c in cov:
            if c["stream"] not in R.TARGETS:
                continue
            if c["used"] == "ladder":
                assert c["stress_worst_extra"] >= -R.GUARD_TOL and not c["guard_reject"]
            if str(c["reason"]).startswith("guard_reject"):
                # 重算入场时的静态情景：被拒档位必须与 build_case 记录一致，且确实存在超额恶化
                s = e.strategy.STREAMS[c["stream"]]
                t0 = date.fromisoformat(c["t0"])
                p20 = panel[(s.weekday, s.h, 0.20, 0.04)][t0]
                p15 = panel[(s.weekday, s.h, 0.15, 0.04)][t0]
                p30 = panel[(s.weekday, s.h, 0.30, 0.04)][t0]
                st = R.stress_drops(p20, p15, p30, c["w15"], c["w30"], slip)
                bad = {f"drop={z['drop']:.0%}" for z in st["rows"] if z["extra"] < -R.GUARD_TOL}
                assert bad and set(c["guard_reject"].split(",")) == bad
                assert c["stress_worst_extra"] == st["worst_extra"] and c["stress_worst_drop"] == st["worst_drop"]
                assert c["stress_worst_extra"] < -R.GUARD_TOL
                assert c["ladder_kind"] in ("identity", "two_tier", "single_tier")
        used = sum(1 for c in cov if c["stream"] in R.TARGETS and c["used"] == "ladder")
        kept = sum(1 for c in cov if c["stream"] in R.TARGETS and c["used"] == "original")
        assert used + kept == sum(len(base[n]) for n in R.TARGETS)


def test_results_json_schema_and_coverage():
    path = HERE / "results.json"
    assert path.exists(), "先跑 run.py 生成 results.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    rows = d["results"]
    assert len(rows) == len(R.CASES) * len(R.CAPITALS) * len(R.SLIPS) * len(R.SIZING_MODES) == 36
    assert {(r["case"], r["capital"], r["slip"], r["sizing_mode"]) for r in rows} == {
        (c, cap, sl, m) for c in R.CASES for cap in R.CAPITALS for sl in R.SLIPS for m in R.SIZING_MODES}
    required = ("case", "capital", "slip", "sizing_mode", "start", "end", "cagr", "dd", "sharpe_full", "worst_m",
                "IS", "REP", "IS_dd", "REP_dd")
    for r in rows:
        assert all(k in r for k in required), r
        assert r["execution"] == "integer" and r["start"] == "2023-06-01" and r["end"] == "2026-09-23"
        assert np.isfinite([r["cagr"], r["dd"], r["sharpe_full"], r["worst_m"], r["IS"], r["REP"], r["IS_dd"], r["REP_dd"]]).all()
    assert len(d["continuous_diagnostic"]) == 18
    assert all(r["execution"] == "continuous_diagnostic" and r["sizing_mode"] == "legacy" for r in d["continuous_diagnostic"])
    assert "agent_proposed_status" in d and "verifier_status" not in d
    e = env()
    # 费用 / 权重 / 结构汇总键齐备
    assert set(d["fees"]) == {f"{c}|{cap}|{sl}" for c in R.CASES for cap in R.CAPITALS for sl in R.SLIPS}
    assert d["conventions"]["fee_per_spread"]["IWM"] == 1.3 and d["conventions"]["log"].startswith("run_log.txt")
    assert d["weight_summary"]["replacements"] == sum(g["ladder_used"] for g in d["coverage"].values())
    assert d["weight_summary"]["two_tier_entries"] == d["weight_summary"]["ladder_kind"].get("two_tier", 0)
    assert set(d["weight_summary"]["ladder_kind"]) <= {"identity", "two_tier", "single_tier"}
    # 压力边界：worst = 全样本最差（最小 extra），best = 最好；两者都从 stress.csv 复核
    st = pl.read_csv(HERE / "stress.csv")
    assert int(d["stress_extra_summary"]["entries"]) == st.select("stream", "slip", "t0").unique().height
    assert abs(d["stress_extra_summary"]["pooled_worst_extra"] - float(st["extra"].min())) < 1e-12
    assert abs(d["stress_extra_summary"]["pooled_best_extra"] - float(st["extra"].max())) < 1e-12
    assert d["stress_extra_summary"]["pooled_worst_extra"] <= d["stress_extra_summary"]["pooled_best_extra"]
    wrow = st.filter(pl.col("extra") == d["stress_extra_summary"]["pooled_worst_extra"])
    assert abs(float(wrow["extra_pct"][0]) - d["stress_extra_summary"]["pooled_worst_extra_pct"]) < 1e-12
    assert (st["extra"] - st["extra_pct"] * st["risk20"]).abs().max() < 1e-9   # extra_pct 定义 = extra / risk20
    daily = pl.read_csv(HERE / "daily_equity.csv")
    base_n = None
    for case in R.CASES:
        for cap in R.CAPITALS:
            for slip in R.SLIPS:
                z = daily.filter((pl.col("case") == case) & (pl.col("capital") == cap) & (pl.col("slip") == slip)
                                 & (pl.col("sizing_mode") == "legacy"))
                assert z.height > 600 and z["equity"].min() > 0
                if case == "baseline":
                    if base_n is None and cap == 25_000 and slip == 0.5:
                        base_n = z.height
                    assert z.height == (base_n or z.height)
    cov = pl.read_csv(HERE / "coverage.csv")
    assert cov.height == sum(len(R.load_all(e, 0.5)[n]) for n in R.load_all(e, 0.5)) * len(R.CASES) * len(R.SLIPS)
    for case in R.CASES:
        for name in R.TARGETS:
            z = cov.filter((pl.col("case") == case) & (pl.col("stream") == name))
            g = d["coverage"][f"{case}|{name}"]
            assert z.height == g["entries"]
            assert g["entries"] == (g["baseline_used"] if case == "baseline"
                                    else g["ladder_used"] + g["original_kept"])
            assert sum(g["ladder_kind"].values()) == g["ladder_used"]
            assert sum(g["ladder_kind"].values()) == int(z.filter(pl.col("used") == "ladder").height)
    sol = pl.read_csv(HERE / "solutions.csv")
    assert set(sol["ladder_kind"].unique()) <= {"identity", "two_tier", "single_tier"}
    assert sol.height == d["weight_summary"]["replacements"]
    assert sol.filter(pl.col("ladder_kind") == "two_tier").height == d["weight_summary"]["two_tier_entries"]
    assert (HERE / "solutions.csv").exists() and (HERE / "stress.csv").exists() and (HERE / "gap_evidence.csv").exists()
    assert (HERE / "integer_deviation.csv").exists()
    # 运行日志
    log = (HERE / "run_log.txt").read_text(encoding="utf-8")
    assert "b2_ladder_research run" in log and "OUT results.json" in log
    assert "network=denied" in log
    assert "verifier_status is owned by the parent verifier" in log
    assert "verifier_status" not in d and "agent_proposed_status" in d
    assert d["generated_utc"] and d["elapsed_s"] > 0
    assert d["delta_basis"]["missing_leg_tag"] and d["delta_basis"]["verification"]
    assert d["integer_deviation"]["ladder_match|1000000|1.0"]["note"]
    assert "total_panel_entries_ungated" in d["delta_gap_summary"]
    assert d["delta_gap_summary"]["proxy_short_leg_only_solve"]


def test_integer_execution_is_primary():
    """主结果按实际整数张成交：P&L = n15·pnl15 + n30·pnl30（含费用），risk ≤ u·risk20，guard 在整数 + 费用下复检。"""
    e, slip = env(), 0.5
    e.fomc_patch(False)
    cal = R.calendar_of([x for ts in R.load_all(e, slip).values() for x in ts])
    e.fomc_patch(True)
    base, panel, dlt = R.load_all(e, slip), R.load_panel(e, slip), e.leg_delta()
    b = R.build_integer(e, "baseline", slip, base, dlt, panel)
    eq0, _, ex0 = R.portfolio_int(b, cal, 25_000)
    ref, _ = R.simulate(e, b, cal, 25_000)
    assert (eq0["equity"] - ref["equity"]).abs().max() == 0 and ex0 == []
    for case in ("ladder_match", "ladder_guard"):
        itr = R.build_integer(e, case, slip, base, dlt, panel)
        _, _, ex = R.portfolio_int(itr, cal, 25_000, guard=case == "ladder_guard", slip=slip)
        lad = [r for r in ex if r["used"] == "ladder"]
        assert lad and all(isinstance(r["n15"], int) and isinstance(r["n30"], int) and r["n15"] + r["n30"] >= 1 for r in lad)
        assert all(r["risk"] <= r["target_risk"] + 1e-9 for r in lad)
        assert all(abs(r["fee"] - 1.3 * (r["n15"] + r["n30"])) < 1e-9 for r in lad)
        if case == "ladder_guard":
            assert all(r["guard_fail"] == "" for r in lad)
            assert any(r["reason"].startswith("integer_guard_reject") for r in ex)
    # 整数压力用实际费用：同张数同合约时 extra 只差费用
    tr = next(x for x in R.build_integer(e, "ladder_match", slip, base, dlt, panel) if "lad" in x.info)
    rows = R.integer_stress(tr.info["lad"], 0, 0, 1.0, slip)
    p20 = tr.info["lad"]["p20"]
    for z in rows:
        S = float(p20["F"][0]) * (1 - z["drop"])
        assert abs(z["orig_pnl"] - R.expiry_pnl(p20, S, slip, float(p20["fee"]))) < 1e-12 and z["ladder_pnl"] == 0


def test_no_scratch_dependency():
    scratch = "pi" + "-desktop"                     # 拆开写，避免自指
    for f in (HERE / "run.py", HERE / "test_run.py"):
        txt = f.read_text(encoding="utf-8")
        assert scratch not in txt
        assert ("/" + "tmp/") not in txt.replace("tempfile.TemporaryDirectory()", "")


def _full_determinism():
    """--full：整条流水线重跑到临时目录，逐行比对 results 与逐日权益。"""
    with tempfile.TemporaryDirectory() as td:
        r2 = R.run(R.DEFAULT_ROOT, Path(td))
        d1 = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
        for a, b in zip(d1["results"], r2["results"]):
            assert a["case"] == b["case"] and a["capital"] == b["capital"] and a["slip"] == b["slip"]
            for k in ("cagr", "dd", "sharpe_full", "worst_m", "IS", "REP", "IS_dd", "REP_dd"):
                assert abs(a[k] - b[k]) < 1e-15, (a["case"], k, a[k], b[k])
        q1 = pl.read_csv(HERE / "daily_equity.csv")
        q2 = pl.read_csv(Path(td) / "daily_equity.csv")
        assert q1.height == q2.height
        assert float((q1["equity"] - q2["equity"]).abs().max()) < 1e-15
        print("FULL determinism OK", r2["generated_utc"])


def replay_case(slip: float, case: str, capital: float):
    """重放某一个 case×capital×slip（与 run.run() 同路径），供费用 / 取整 / 结构核对。"""
    e = env()
    e.fomc_patch(False)
    base0 = R.load_all(e, slip)
    cal = R.calendar_of([x for ts in base0.values() for x in ts])
    e.fomc_patch(True)
    base = R.load_all(e, slip)
    trades, cov = R.build_case(e, case, slip, base, e.leg_delta(), R.load_panel(e, slip))
    eq, done = R.simulate(e, trades, cal, capital)
    return e, trades, cov, done, cal


def missing_leg_check(day: pl.DataFrame, reason: str, strikes: dict) -> set:
    """reason 点名的腿必须真的缺 delta，且最早检查到的那一档要报全（solve_entry 按 15→30→20 早退）。"""
    named = set(reason.split(":", 1)[1].split("+"))
    assert named <= set(strikes), reason

    def finite(tag: str) -> bool:
        r = day.filter(pl.col("strike") == float(strikes[tag]))
        return r.height == 1 and bool(np.isfinite(float(r["delta"][0])))

    missing = {tag for tag in strikes if not finite(tag)}
    assert named <= missing, (named, missing, reason)
    for tier in ("15", "30", "20"):
        t = {f"s{tier}", f"l{tier}"}
        if named & t:
            assert named == (missing & t), (named, missing, reason)
            break
    return missing


def test_net_delta_uses_per_leg_cached_greeks():
    """净 Delta 逐条腿来自 _enriched 的真实 Greeks：不是面板 dS（短腿 |Δ|），也不是目标 Δ。"""
    e = env()
    panel, dlt = R.load_panel(e), e.leg_delta()
    q = pl.read_parquet(e.opt / R.ENRICHED_FILE, columns=["date", "expiration", "right", "strike", "bid", "delta"])
    solved = fallback = 0
    for name in R.TARGETS:
        s = e.strategy.STREAMS[name]
        for t0, p20 in sorted(panel[(s.weekday, s.h, 0.20, 0.04)].items()):
            p15 = panel[(s.weekday, s.h, 0.15, 0.04)].get(t0)
            p30 = panel[(s.weekday, s.h, 0.30, 0.04)].get(t0)
            strikes = {"s15": p15["Ks"], "l15": p15["Kl"], "s30": p30["Ks"], "l30": p30["Kl"],
                       "s20": p20["Ks"], "l20": p20["Kl"]}
            day = q.filter((pl.col("date") == t0) & (pl.col("expiration") == p20["E"]) & (pl.col("right") == "P"))
            for tag, k in strikes.items():
                r = day.filter(pl.col("strike") == float(k))
                assert r.height == 1, (name, t0, tag, k)          # 真实缓存里就有该挂牌合约
                if tag.startswith("s"):                           # 短腿由 by_delta 选出：bid > 0 且 delta 有限
                    assert float(r["bid"][0]) > 0 and np.isfinite(float(r["delta"][0])), (name, t0, tag)
            sol = R.solve_entry(p20, p15, p30, dlt, 0.5)
            if not sol.ok:
                assert sol.reason.startswith("missing_delta:"), sol.reason
                missing_leg_check(day, sol.reason, strikes)
                fallback += 1
                continue
            nd = {t: -dlt[(t0, p20["E"], "P", float(strikes[f"s{t}"]))][0]
                  + dlt[(t0, p20["E"], "P", float(strikes[f"l{t}"]))][0] for t in ("15", "30", "20")}
            assert abs(nd["15"] - sol.d15) < 1e-12 and abs(nd["30"] - sol.d30) < 1e-12
            assert abs(nd["20"] - sol.d20) < 1e-12
            assert dlt[(t0, p20["E"], "P", float(p20["Ks"]))][0] < 0      # 真实 put delta 为负
            assert abs(sol.d20 - abs(float(p20["dS"][0]))) > 1e-9         # dS ≠ 净 Δ，也不是目标 0.15/0.20/0.30
            solved += 1
    assert solved >= 100 and fallback >= 100, (solved, fallback)


def test_ladder_kind_and_legs_match_contracts():
    """结构分类与腿必须对得上真实合约：identity = 与原交易同合约；two_tier = 四条腿都是正权重那两档。"""
    e = env()
    dlt = e.leg_delta()
    counts = {"identity": 0, "two_tier": 0, "single_tier": 0}
    for slip in R.SLIPS:
        panel = R.load_panel(e, slip)
        base = R.load_all(e, slip)
        trades, cov = R.build_case(e, "ladder_match", slip, base, dlt, panel)
        orig = {(x.info["stream"], x.t0): x for ts in base.values() for x in ts}
        for t in trades:
            lad = (t.info or {}).get("ladder")
            if not lad:
                continue
            s = e.strategy.STREAMS[t.info["stream"]]
            p20 = panel[(s.weekday, s.h, 0.20, 0.04)][t.t0]
            p15 = panel[(s.weekday, s.h, 0.15, 0.04)][t.t0]
            p30 = panel[(s.weekday, s.h, 0.30, 0.04)][t.t0]
            assert lad["kind"] == R.ladder_kind(R.solve_entry(p20, p15, p30, dlt, slip), p20, p15, p30)
            counts[lad["kind"]] += 1
            want = []
            for w, p in ((lad["w15"], p15), (lad["w30"], p30)):
                if w > 0:
                    want += [(float(p["Ks"]), -1), (float(p["Kl"]), 1)]
            assert [(float(lg.strike), lg.qty) for lg in t.legs] == want, (t.t0, lad["kind"])
            assert all(lg.exp == p20["E"] and lg.right == "P" for lg in t.legs)
            assert abs(t.risk - R.spread_risk(p20, slip)) < 1e-9
            if lad["kind"] == "identity":                       # 退化为原件：合约、现金流、逐日 P&L 都一致
                o = orig[(t.info["stream"], t.t0)]
                assert [(float(lg.strike), lg.qty) for lg in t.legs] == [(float(lg.strike), lg.qty) for lg in o.legs]
                assert abs(t.cost0 - o.cost0) < 1e-9 and abs(t.risk - o.risk) < 1e-6
                assert np.max(np.abs(np.asarray(t.pnl) - np.asarray(o.pnl))) < 1e-9
                assert len(t.dates) == len(o.dates) and all(a == b for a, b in zip(t.dates, o.dates))
            else:
                assert lad["w15"] > 0 and lad["w30"] > 0 and len(t.legs) == 4
    assert counts["identity"] >= 50 and counts["two_tier"] >= 100, counts
    assert sum(counts.values()) == 190, counts


def test_integer_deviation_and_fees_accounting():
    """整数偏差只在正权重档被抹成 0 张时计；费用给引擎口径与整数张计划两套，差异必须很小。"""
    e = env()
    d = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
    fee_unit = R.fee_units(e)
    for slip in R.SLIPS:
        for case in R.CASES:
            for capital in R.CAPITALS:
                key = f"{case}|{capital}|{slip}"
                fee, agg = d["fees"][key], d["integer_deviation"][key]
                if case == "baseline":
                    assert agg["entries"] == 0 and fee["ladder_units"] == 0 and fee["engine_fee"] > 0
                    assert abs(fee["engine_fee"] - fee["integer_plan_fee"]) < 1e-9
                    continue
                _, _, _, done, _ = replay_case(slip, case, capital)
                assert R.fees(done, fee_unit) == fee
                agg2, rows = R.integer_deviation(done)
                assert agg2 == agg
                assert agg["entries"] == agg["structural_single_tier_entries"] + agg["two_tier_entries"]
                assert agg["zero_leg_entries"] == sum(1 for r in rows if r["zero_leg"])
                assert all(r["units"] >= 1 and r["units"].is_integer() for r in rows)
                # 实测：正权重档位从未被取整抹成 0 张（$1M 张数远大于 1，结构上不可能）
                if capital >= 100_000:
                    assert agg["zero_leg_entries"] == 0, agg
                assert abs(fee["engine_fee"] - fee["integer_plan_fee"]) < 0.01 * fee["engine_fee"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    a = ap.parse_args()
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"PASS {t.__name__}", flush=True)
    if a.full:
        _full_determinism()
    print(f"ALL {len(tests)} TESTS PASSED")


if __name__ == "__main__":
    main()
