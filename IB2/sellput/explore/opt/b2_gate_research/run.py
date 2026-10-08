"""B2 持仓重叠门控研究：跑固定矩阵，产出 results.json / results.csv / equity.csv / decisions.csv /
definition_diff.csv。

固定矩阵（不新增选参点）：三配置 × $25k/$100k/$1M × slip 0.5/1.0 × 定仓时点 legacy/current_equity。
触发口径：gate_half 用**冻结口径** —— 存续且累计浮亏 `total < 0`（含开仓滑点与佣金）。
`market < 0`（排除开仓摩擦）只作**定义诊断**（results.json → definition_audit / definition_comparison，
以及 definition_diff.csv），不是候选、不进主矩阵。
命令行：
    PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
      .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_gate_research/run.py
默认离线（禁 socket、只读已有 parquet 与 out/trades 缓存，缺缓存 fail closed）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

import gate_lib as gl

# 核对口径：笔记 Results/Calendar and execution controls 里父代理已算过的 B2 基准（补齐 2023-06-14 后）。
# 只用来核对本重放器是否复现基准，不写进任何结果；差得超过容差就报错退出。
REFERENCE = {
    (25_000, 0.5): (2.3398, -0.1698),
    (100_000, 0.5): (2.4814, -0.1702),
    (1_000_000, 0.5): (2.5273, -0.1710),
    (25_000, 1.0): (2.1871, -0.1674),
}
REF_TOL = 0.0005

# 判据修正前的 gate_half（market 口径为主）：旧 out/results.json 的逐行数字。现在是**定义诊断**列，
# 用来证明「只换了触发定义」，其余口径没动。(cagr, dd, triggers, halved_orders, target_units)
PRE_FIX_GATE_HALF = {
    (25000, 0.5, "legacy"): (2.0930230981270075, -0.17005419729629945, 157, 45, 7143.0),
    (25000, 0.5, "current_equity"): (2.089746363589743, -0.1866010298140547, 157, 45, 7225.0),
    (100000, 0.5, "legacy"): (2.1919603225354374, -0.1791042125601191, 157, 45, 31588.0),
    (100000, 0.5, "current_equity"): (2.194633067363536, -0.19354181887594046, 157, 45, 32184.0),
    (1000000, 0.5, "legacy"): (2.2339515085320003, -0.17961429252825156, 157, 45, 329401.0),
    (1000000, 0.5, "current_equity"): (2.237931416490221, -0.1948419645901489, 157, 45, 335913.0),
    (25000, 1.0, "legacy"): (1.9373634256637735, -0.17385348378059284, 157, 45, 6275.0),
    (25000, 1.0, "current_equity"): (1.927852242056503, -0.18963882935765375, 157, 45, 6317.0),
    (100000, 1.0, "legacy"): (2.0350099124189818, -0.18148419010879258, 157, 45, 27897.0),
    (100000, 1.0, "current_equity"): (2.038677171778825, -0.195546492881276, 157, 45, 28449.0),
    (1000000, 1.0, "legacy"): (2.0780343099370797, -0.18212972977602515, 157, 45, 291664.0),
    (1000000, 1.0, "current_equity"): (2.0802628331429642, -0.1971860464065024, 157, 45, 297061.0),
}

DDIFF_SCHEMA = {
    "date": pl.Utf8, "capital": pl.Float64, "slip": pl.Float64, "sizing_mode": pl.Utf8,
    "trigger_total": pl.Boolean, "trigger_market": pl.Boolean,
    "total_filled_units": pl.Float64, "market_filled_units": pl.Float64, "baseline_filled_units": pl.Float64,
    "total_target_units": pl.Float64, "market_target_units": pl.Float64, "baseline_target_units": pl.Float64,
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=gl.ROOT, help="仓库根（默认从 __file__ 推出）")
    ap.add_argument("--out", type=Path, default=gl.OUT, help="输出目录")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if gl.GATE_BASIS != "total":
        raise SystemExit("主矩阵必须用冻结口径 total；market 只能作定义诊断")

    off = gl.Offline(a.root)
    cal = off.calendar(0.5)                      # 固定 B2 日历（三配置 + 两 slip 共用）
    cal_alt = off.calendar(1.0)
    extra = sorted(set(cal_alt) - set(cal))
    missing = sorted(set(cal) - set(cal_alt))

    rows, eq_frames, dec_rows = [], [], []
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for case in gl.CASES:
            for capital in gl.CAPITALS:
                for mode in gl.SIZING_MODES:
                    eq, done, log = off.simulate(trades, cal, capital, case, mode)
                    rows.append(off.stat_row(eq, done, log, case, capital, slip, mode))
                    eq_frames.append(gl.equity_long(eq, case, capital, slip, mode))
                    dec_rows += gl.decision_rows(log, capital, slip)

    # 基准核对：legacy 基准必须复现父代理补齐日历时点的 B2
    checks = []
    for (capital, slip), (cagr, dd) in REFERENCE.items():
        row = next(r for r in rows if r["case"] == "baseline" and r["capital"] == capital
                   and r["slip"] == slip and r["sizing_mode"] == "legacy")
        ok = abs(row["cagr"] - cagr) <= REF_TOL and abs(row["dd"] - dd) <= REF_TOL
        checks.append(dict(capital=capital, slip=slip, expected_cagr=cagr, expected_dd=dd,
                           got_cagr=row["cagr"], got_dd=row["dd"], ok=bool(ok)))
    if not all(c["ok"] for c in checks):
        raise SystemExit(f"基准核对失败，停止宣称任何比较：{checks}")

    pl.DataFrame([{k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                   for k, v in r.items()} for r in rows]).write_csv(out / "results.csv")
    pl.concat(eq_frames).write_csv(out / "equity.csv")
    pl.DataFrame(dec_rows).write_csv(out / "decisions.csv")

    # ---------------------------------------------------------------- 定义诊断（不新增候选）
    comp = {}          # (capital, slip, mode) -> definition_comparison
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for capital in gl.CAPITALS:
            for mode in gl.SIZING_MODES:
                comp[(capital, slip, mode)] = off.definition_comparison(trades, cal, capital, slip, mode)
    diff_rows = [r for c in comp.values() for r in c["differences"]]
    pl.DataFrame(diff_rows, schema=DDIFF_SCHEMA).write_csv(out / "definition_diff.csv")

    gate_rows = [r for r in rows if r["case"] == "gate_half" and r["sizing_mode"] == "legacy"]
    audit = {f"capital{int(r['capital'])}_slip{r['slip']}": {
        "trigger_days_primary_total": r["trigger_days_primary_definition"],
        "trigger_mondays_primary_total": r["trigger_mondays_primary_definition"],
        "halved_orders_primary_total": r["halved_orders_primary_definition"],
        "trigger_days_market_diagnostic": r["trigger_days_market_definition"],
        "trigger_mondays_market_diagnostic": r["trigger_mondays_market_definition"],
        "halved_orders_market_diagnostic": r["halved_orders_market_definition"],
        "primary_only_trigger_days": r["primary_only_trigger_days"],
        "primary_only_trigger_dates": r["primary_only_trigger_dates"],
        "market_only_trigger_days": r["market_only_trigger_days"],
        "gate_halved_days": r["triggers"], "gate_halved_mondays": r["trigger_mondays"],
        "target_orders": r["target_orders"], "target_fills": r["target_fills"]}
        for r in gate_rows}
    n_mondays = sum(d.weekday() == 0 for d in cal)
    gate_mondays = {(int(r["capital"]), r["slip"]): (r["trigger_mondays"], r["triggers"],
                                                     r["trigger_mondays_primary_definition"])
                    for r in gate_rows}
    anti_degeneracy = {
        "gate_target": gl.GATE_TARGET, "calendar_mondays": n_mondays,
        "gate_halved_mondays_vs_calendar": {f"capital{c}_slip{s}": [m, t, pm]
                                            for (c, s), (m, t, pm) in sorted(gate_mondays.items())},
        "note": "笔记提醒「不要把上一周五开仓费用造成的必然浮亏当周一信号，那会退化成几乎恒定的周一减仓」。"
                "冻结的 total 口径减半的周一数远小于日历周一数（见上），额外多出来的触发日全部列在 "
                "primary_only_trigger_dates；market 定义只作诊断，不替换判据。",
    }

    corr = {}
    pre_fix_checks = []
    for (capital, slip, mode), c in comp.items():
        key = f"capital{int(capital)}_slip{slip}_{mode}"
        corr[key] = {"n_trigger_days_primary_total": c["n_trigger_days_primary"],
                     "n_trigger_days_market_diagnostic": c["n_trigger_days_market"],
                     "trigger_dates_primary_only": c["trigger_dates_primary_only"],
                     "trigger_dates_market_only": c["trigger_dates_market_only"],
                     "n_target_order_diff_days": c["n_differences_in_target_orders"],
                     "target_order_diff": c["differences"],
                     "metrics_primary_total": c["metrics"]["total"],
                     "metrics_market_diagnostic": c["metrics"]["market"],
                     "metrics_delta_primary_minus_market": c["metrics_delta_primary_minus_market"]}
        ref = PRE_FIX_GATE_HALF[(int(capital), slip, mode)]
        m = c["metrics"]["market"]
        ok = (abs(m["cagr"] - ref[0]) <= 1e-9 and abs(m["dd"] - ref[1]) <= 1e-9
              and m["triggers"] == ref[2] and m["halved_orders"] == ref[3] and m["target_units"] == ref[4])
        pre_fix_checks.append(dict(capital=capital, slip=slip, sizing_mode=mode,
                                   expected=dict(cagr=ref[0], dd=ref[1], triggers=ref[2],
                                                 halved_orders=ref[3], target_units=ref[4]),
                                   got=dict(cagr=m["cagr"], dd=m["dd"], triggers=m["triggers"],
                                            halved_orders=m["halved_orders"], target_units=m["target_units"]),
                                   ok=bool(ok)))
    if not all(x["ok"] for x in pre_fix_checks):
        raise SystemExit(f"market 定义诊断未复现判据修正前的 gate_half：{pre_fix_checks}")

    doc = {
        "agent_proposed_status": {
            "baseline": "reproduced: 与父代理补齐 2023-06-14 后的 B2 基准一致（见 reference_checks）",
            "gate_half": "candidate_not_adopted（冻结 total 口径；见 results 与 definition_comparison；"
                         "market 口径只作定义诊断）",
            "unconditional_half": "candidate_not_adopted（对照项，不主张替代 B2）",
            "note": "本文件只是 agent 提出的研究结果，verifier_status 由父代理记录；不宣布替代 B2。",
        },
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python": sys.version.split()[0],
        "command": " ".join([sys.executable, *sys.argv]),
        "definitions": {
            "tier": gl.TIER, "weights": off.tier, "target_stream": gl.GATE_TARGET,
            "spy_multi_streams": sorted(off.spy_multi),
            "gate_half": "旧仓当日损益入账并剔除当天退出的仓后，任一尚未退出的 SPY 多日(h>=2)仓"
                         "**累计浮亏 total < 0** → 当日新开 iwm_mon2 风险预算 ×0.5",
            "unconditional_half": "iwm_mon2 风险预算无条件 ×0.5",
            "trigger_basis_primary": "total=累计浮亏（含开仓滑点与佣金，= market − entry_cost）< 0，冻结口径",
            "trigger_basis_diagnostic": "market=当日中间价盯市 − 开仓中间价（排除开仓摩擦）< 0；"
                                        "只用于 definition_audit / definition_comparison / definition_diff.csv",
            "trigger_basis_relation": "entry_cost ≥ 0 ⇒ market ≥ total ⇒ {market 触发日} ⊆ {total 触发日}",
            "sizing_mode": "legacy=原 bt.portfolio 上一日权益定仓；current_equity=单列敏感性，含当日旧仓损益后定仓（三配置同处理）",
            "fomc_patch": f"进程内补 {gl.FOMC_PATCH}（基准候选同时生效，events.parquet 未改）",
            "integer_units": True, "interest": None, "max_util": gl.MAX_UTIL,
            "risk_frac": gl.RISK_FRAC, "fee": "books.FEE（SPY/IWM 0.65/腿），已含在缓存 P&L",
        },
        "calendar": {"start": str(cal[0]), "end": str(cal[-1]), "n_days": len(cal),
                     "slip1_0_extra_days": [str(d) for d in extra],
                     "slip1_0_missing_days": [str(d) for d in missing]},
        "reference_checks": checks,
        "definition_audit": audit,
        "anti_degeneracy_check": anti_degeneracy,
        "pre_fix_market_basis_checks": pre_fix_checks,
        "definition_comparison": corr,
        "results": rows,
    }
    (out / "results.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"calendar {cal[0]} → {cal[-1]} n={len(cal)}; 1.0-only days={len(extra)} missing={len(missing)}")
    print(f"trigger basis: primary={gl.GATE_BASIS} (frozen) / diagnostic=market")
    print(f"{'case':<19}{'cap':>9}{'slip':>5} {'mode':<15}{'cagr':>9}{'dd':>8}{'ShFull':>8}"
          f"{'REP':>9}{'REP_dd':>8}{'trig':>5}{'trigMon':>8}{'halvOrd':>8}{'fills':>6}")
    for r in rows:
        print(f"{r['case']:<19}{int(r['capital']):>9}{r['slip']:>5} {r['sizing_mode']:<15}"
              f"{r['cagr']:>9.2%}{r['dd']:>8.2%}{r['sharpe_full']:>8.3f}{r['REP']:>9.2%}"
              f"{r['REP_dd']:>8.2%}{r['triggers']:>5}{r['trigger_mondays']:>8}"
              f"{r['halved_orders']:>8}{r['fills']:>6}")
    print("definition_audit", json.dumps(audit, ensure_ascii=False))
    print("anti_degeneracy_check", json.dumps(anti_degeneracy["gate_halved_mondays_vs_calendar"],
                                              ensure_ascii=False))
    print("pre_fix_market_basis_checks", json.dumps(
        [{k: v for k, v in c.items() if k != "got"} | {"ok": c["ok"]} for c in pre_fix_checks],
        ensure_ascii=False))
    for key, c in corr.items():
        print(f"definition_comparison {key}: trig_primary={c['n_trigger_days_primary_total']} "
              f"trig_market={c['n_trigger_days_market_diagnostic']} "
              f"target_order_diff_days={c['n_target_order_diff_days']} "
              f"primary_only={c['trigger_dates_primary_only']} "
              f"delta_cagr={c['metrics_delta_primary_minus_market']['cagr']:.4f} "
              f"delta_dd={c['metrics_delta_primary_minus_market']['dd']:.4f} "
              f"delta_halved={c['metrics_delta_primary_minus_market']['halved_orders']}")
    print("OUT", out)


if __name__ == "__main__":
    main()
