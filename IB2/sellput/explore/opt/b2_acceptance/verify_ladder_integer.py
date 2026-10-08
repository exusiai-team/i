"""父代理验收：分层研究的整数执行主结果。

只读 b2_ladder_research 的 execution.csv（实际 n15/n30 张）与既有缓存，用本文件自己的账本
（不调用 run.portfolio_int / bt.portfolio）逐日重建 36 条整数权益，与 daily_equity.csv 比对；另查：
整数张、实际 risk ≤ 原结构 u 组 risk、guard 成交在整数 + 费用下五档都不劣、baseline legacy = 参考基准。
输出 ladder_integer_verification.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
LAD = HERE.parent / "b2_ladder_research"
sys.path.insert(0, str(LAD))
import run as R  # noqa: E402  只用数据加载器（Env/load_all/load_panel/calendar_of）与 expiry_pnl 公式


def ledger(trades, cal, capital, mode, fills, p15of, p30of):
    eq, opened, out = float(capital), [], []
    by = {}
    for tr in trades:
        by.setdefault(tr.t0, []).append(tr)
    for t in cal:
        pnl_today = 0.0
        nxt = []
        for arr, risk, dates, k in opened:
            while k < len(dates) and dates[k] <= t:
                pnl_today += arr[k]
                k += 1
            if k < len(dates):
                nxt.append((arr, risk, dates, k))
        opened = nxt
        used = sum(r for _, r, _, _ in opened)
        base = eq + pnl_today if mode == "current_equity" else eq
        for tr in by.get(t, []):
            u = np.floor(0.1 * tr.info["w"] * base / tr.risk)
            if u * tr.risk > base - used:
                u = np.floor((base - used) / tr.risk)
            if u <= 0:
                continue
            f = fills.get((str(t), tr.info["stream"]))
            if f is not None:
                assert f["units"] == u, (t, tr.info["stream"], f["units"], u)
            if f is not None and f["used"] == "ladder":
                a = f["n15"] * np.asarray(p15of(tr)["pnl"], float) + f["n30"] * np.asarray(p30of(tr)["pnl"], float)
                risk = f["risk"]
            else:
                a, risk = [u * v for v in tr.pnl], u * tr.risk
            pnl_today += a[0]
            used += risk
            if len(tr.dates) > 1:
                opened.append((a, risk, list(tr.dates), 1))
        eq += pnl_today
        out.append(eq / capital)
    return np.array(out)


def main():
    env = R.Env(R.DEFAULT_ROOT)
    env.fomc_patch(False)
    cal = R.calendar_of([x for ts in R.load_all(env, 0.5).values() for x in ts])
    env.fomc_patch(True)
    ex = pl.read_csv(LAD / "execution.csv", infer_schema_length=None)
    daily = pl.read_csv(LAD / "daily_equity.csv", try_parse_dates=True)
    res = json.loads((LAD / "results.json").read_text(encoding="utf-8"))
    ref = json.loads((HERE / "reference_results.json").read_text(encoding="utf-8"))
    checks, worst = [], 0.0
    for slip in R.SLIPS:
        base = R.load_all(env, slip)
        panel = R.load_panel(env, slip)
        trades = [x for ts in base.values() for x in ts]

        def pof(d):
            return lambda tr: panel[(env.strategy.STREAMS[tr.info["stream"]].weekday, 1, d, 0.04)][tr.t0]
        for case in R.CASES:
            for mode in R.SIZING_MODES:
                for cap in R.CAPITALS:
                    z = ex.filter((pl.col("case") == case) & (pl.col("capital") == cap) & (pl.col("slip") == slip)
                                  & (pl.col("sizing_mode") == mode))
                    fills = {(r["t0"], r["stream"]): r for r in z.iter_rows(named=True)}
                    lad = z.filter(pl.col("used") == "ladder")
                    if lad.height:
                        assert (lad["n15"] % 1 == 0).all() and (lad["n30"] % 1 == 0).all()
                        assert ((lad["n15"] + lad["n30"]) >= 1).all()
                        assert (lad["risk"] <= lad["target_risk"] + 1e-6).all()
                        if case == "ladder_guard":
                            assert lad["guard_fail"].fill_null("").str.len_chars().max() == 0
                    mine = ledger(trades, cal, cap, mode, fills, pof(0.15), pof(0.30))
                    theirs = daily.filter((pl.col("case") == case) & (pl.col("capital") == cap) & (pl.col("slip") == slip)
                                          & (pl.col("sizing_mode") == mode))["equity"].to_numpy()
                    d = float(np.abs(mine - theirs).max())
                    worst = max(worst, d)
                    checks.append(dict(case=case, slip=slip, capital=cap, sizing_mode=mode, max_abs_diff=d,
                                       ladder_fills=lad.height, attempts=z.height))
                    assert d < 1e-12, (case, slip, cap, mode, d)
    # baseline legacy = 父代理参考
    refrows = {(r["capital"], r["slip"]): r for r in ref["results"]} if "results" in ref else {}
    base_ok = []
    for r in res["results"]:
        if r["case"] == "baseline" and r["sizing_mode"] == "legacy" and (r["capital"], r["slip"]) in refrows:
            q = refrows[(r["capital"], r["slip"])]
            base_ok.append(abs(r["cagr"] - q["cagr"]) < 1e-9 and abs(r["dd"] - q["dd"]) < 1e-9)
    out = dict(owner="parent_verifier", checks=checks, max_abs_equity_diff=worst,
               baseline_vs_reference=dict(compared=len(base_ok), all_equal=all(base_ok)),
               verdict="integer replay reproduced from execution.csv contracts" if worst < 1e-12 else "FAIL")
    (HERE / "ladder_integer_verification.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "checks"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
