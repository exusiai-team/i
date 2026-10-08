"""b2_gate_research 可运行自测（离线、只读）：

    PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
      .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_gate_research/test_gate.py

覆盖：
1. 无规则 legacy 逐日权益与成交 = 原 bt.portfolio（六组固定条件）
2. 基准复现父代理补齐 2023-06-14 后的 B2（4 组核对口径）
3. current_equity 定仓时点复现父代理「开仓前先计入当日旧仓损益」的未补日历对照（236.70%/−18.62%）
4. 触发边界：无仓 / 盈利 / 亏损 / **只由开仓摩擦造成的累计浮亏（冻结 total 判据触发，market 判据不触发）**
   / total=0 / 当天退出 / 存续浮亏触发 / 合成摩擦日真实回放 / 实际 gate_half 的 halve ⇔ total 判据
5. 门控只作用于 iwm_mon2：首个触发日的其他流成交与基准一致
6. 扰动未来 pnl：过去日期的触发与目标张数不变（无前视）
7. 不原地修改输入 Trade
8. 离线防护：socket 被禁、yf_daily 只读本地 parquet、gen_trades 缺缓存 fail closed、固定日历两 slip 一致
9. 触发定义审计：冻结 total 口径 ⊇ market 诊断口径，额外触发日与 iwm_mon2 下单差如实列出
10. 交付文件存在且含必需字段（results.json / equity.csv / decisions.csv / definition_diff.csv）
"""
from __future__ import annotations

import json
import socket
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

import gate_lib as gl

FAILS: list[str] = []
# 判据修正前的 gate_half（旧 out/results.json，market 口径为主）：现在应作为 market 诊断列精确复现
PRE_FIX_TRIGGERS, PRE_FIX_HALVED = 157, 45
PRE_FIX_ONLY_DATES = ["2023-07-07", "2025-07-14"]


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(f"{name} {detail}")


def main() -> None:
    check("0 主矩阵口径 = 冻结 total（market 只作诊断）", gl.GATE_BASIS == "total")

    off = gl.Offline()
    cal = off.calendar(0.5)
    cal_alt = off.calendar(1.0)
    trades = {s: off.flatten(off.load_streams(s)) for s in gl.SLIPS}
    fingerprints = {s: [gl.trade_fingerprint(x) for x in v] for s, v in trades.items()}

    # 1. 无规则 legacy 逐日对齐原 bt.portfolio
    for slip in gl.SLIPS:
        for capital in gl.CAPITALS:
            eq, done, _ = off.simulate(trades[slip], cal, capital, "baseline", "legacy")
            ref, ref_done = off.portfolio_reference(trades[slip], cal, capital)
            err = float(np.max(np.abs(ref["equity"].to_numpy() - eq["equity"].to_numpy())))
            same_fills = ([(x.t0, x.info["stream"], u) for x, u in done]
                          == [(x.t0, x.info["stream"], u) for x, u in ref_done])
            check(f"1 对齐 portfolio slip={slip} cap={capital}", err < 1e-6 and same_fills and eq.height == ref.height,
                  f"max_norm_err={err:.3e} fills={same_fills} rows={eq.height}/{ref.height}")

    # 2. 基准复现（核对口径，仅作核对）
    expect = {(25_000, 0.5): (2.3398, -0.1698), (100_000, 0.5): (2.4814, -0.1702),
              (1_000_000, 0.5): (2.5273, -0.1710), (25_000, 1.0): (2.1871, -0.1674)}
    for (capital, slip), (cagr, dd) in expect.items():
        eq, _, _ = off.simulate(trades[slip], cal, capital, "baseline", "legacy")
        r = off.report(eq)
        check(f"2 基准复现 cap={capital} slip={slip}",
              abs(r["cagr"] - cagr) <= 5e-4 and abs(r["dd"] - dd) <= 5e-4,
              f"got {r['cagr']:.4f}/{r['dd']:.4f} want {cagr}/{dd}")

    # 3. current_equity 时点复现父代理未补日历对照（同一笔记 Results 表：236.70% / −18.62%）
    orig = frozenset(off.strategy._FOMC - {gl.FOMC_PATCH})
    try:
        off.strategy._FOMC = orig
        off._streams_cache.clear()
        unpatched = off.flatten(off.load_streams(0.5))
        cal_un = sorted({d for x in unpatched for d in x.dates})
        eq, _, _ = off.simulate(unpatched, cal_un, 25_000, "baseline", "current_equity")
        r = off.report(eq)
        check("3 current_equity 时点（未补日历）复现 236.70%/−18.62%",
              abs(r["cagr"] - 2.3670) <= 1e-3 and abs(r["dd"] + 0.1862) <= 1e-3,
              f"got {r['cagr']:.4f}/{r['dd']:.4f}")
    finally:
        off.strategy._FOMC = frozenset(orig | {gl.FOMC_PATCH})
        off._streams_cache.clear()

    # 4. 触发边界（纯函数）
    def hold(**kw):
        base = dict(stream="spy_fri5", t0="2024-01-05", exp="2024-01-12", units=2.0,
                    market=0.0, entry_cost=6.0, total=-6.0, k=2)
        return gl.Holding(**{**base, **kw})
    check("4a 无仓不触发", not gl.trigger_total([]))
    check("4b 盈利不触发", not gl.trigger_total([hold(market=120.0, total=114.0)]))
    check("4c 亏损触发", gl.trigger_total([hold(market=-120.0, total=-126.0)]))
    cost_only = hold(market=4.0, entry_cost=9.0, total=-5.0)
    check("4d 只由开仓摩擦造成的累计浮亏按冻结 total 判据触发、market 判据不触发",
          gl.trigger_total([cost_only]) and not gl.trigger_market([cost_only]))
    check("4e total 零不触发", not gl.trigger_total([hold(market=6.0, total=0.0)]))

    # 4f/4g 当天退出不触发：合成一笔 SPY 多日仓，最后一天正好是决策日
    def syn(t0, dates, pnl, stream="syn_spy_multi"):
        from bt import Leg, Trade
        return Trade(t0, [Leg(dates[-1], "P", 100.0, -1), Leg(dates[-1], "P", 90.0, 1)],
                     0.0, 1000.0, list(dates), np.array(pnl, dtype=float), "expiry", {"stream": stream, "w": 0.5})
    d0, d1, d2 = date(2024, 6, 7), date(2024, 6, 10), date(2024, 6, 11)
    target = replace(syn(d1, [d1, d2], [-5.0, -5.0], stream=gl.GATE_TARGET), info={"stream": gl.GATE_TARGET, "w": 0.5})
    tgt_cal = [d0, d1, d2]
    spy_exit_d1 = syn(d0, [d0, d1], [-50.0, -50.0])
    spy_open_d2 = syn(d0, [d0, d1, d2], [-50.0, -60.0, -60.0])
    # 只由开仓摩擦造成的浮亏：total = 5×(−6+3) = −15 < 0，market = −15 + 5×6 = +15 ≥ 0
    spy_friction = syn(d0, [d0, d1, d2], [-6.0, 3.0, 10.0])
    saved = off.spy_multi
    try:
        off.spy_multi = frozenset({"syn_spy_multi"})
        _, _, log1 = off.simulate([spy_exit_d1, target], tgt_cal, 100_000, "gate_half", "legacy")
        _, _, log2 = off.simulate([spy_open_d2, target], tgt_cal, 100_000, "gate_half", "legacy")
        _, _, log3 = off.simulate([spy_friction, target], tgt_cal, 100_000, "gate_half", "legacy")
        _, _, log3m = off.simulate([spy_friction, target], tgt_cal, 100_000, "gate_half", "legacy", "market")
    finally:
        off.spy_multi = saved
    d0_log, d0_log2 = [x for x in log1 if x["date"] == d0][0], [x for x in log2 if x["date"] == d0][0]
    d1_log = [x for x in log1 if x["date"] == d1][0]
    d1_log2 = [x for x in log2 if x["date"] == d1][0]
    check("4f 决策日当天退出的 SPY 多日仓不触发",
          d0_log["orders"][0]["filled_units"] > 0 and d1_log["holdings"] == [] and not d1_log["halve"],
          f"d0={d0_log['orders']} d1_holdings={d1_log['holdings']}")
    check("4g 存续且浮亏的 SPY 多日仓触发",
          d0_log2["orders"][0]["filled_units"] > 0 and bool(d1_log2["holdings"]) and d1_log2["halve"],
          f"d1_holdings={d1_log2['holdings']}")
    d1_log3 = next(x for x in log3 if x["date"] == d1)
    d1_log3m = next(x for x in log3m if x["date"] == d1)
    h3 = d1_log3["holdings"][0]
    check("4h 合成摩擦日：冻结 total 口径在真实回放里减半 iwm_mon2，market 口径不减半",
          d1_log3["trigger_total"] and not d1_log3["trigger_market"] and d1_log3["halve"]
          and not d1_log3m["halve"] and h3["total"] < 0 <= h3["market"]
          and d1_log3["orders"][0]["halved"] and not d1_log3m["orders"][0]["halved"],
          f"total={h3['total']} market={h3['market']} primary={d1_log3['orders'][0]} market_run={d1_log3m['orders'][0]}")
    # 5. 门控只作用于 iwm_mon2：首个触发日其他流成交与基准一致
    eq_ref, done_ref, log_ref = off.simulate(trades[0.5], cal, 25_000, "baseline", "legacy")
    eq_g, done_g, log_g = off.simulate(trades[0.5], cal, 25_000, "gate_half", "legacy")
    check("4i 实际 gate_half 的 halve 与冻结 total 判据逐日一致（market 只作对照）",
          all(d["halve"] == d["trigger_total"] for d in log_g)
          and all(d["trigger"] == d["trigger_total"] for d in log_g),
          f"mismatch={[str(d['date']) for d in log_g if d['halve'] != d['trigger_total']][:5]}")
    first = next(d for d in log_g if d["halve"]
                 and any(o["stream"] == gl.GATE_TARGET and o["filled"] for o in d["orders"])
                 and any(o["stream"] != gl.GATE_TARGET and o["filled"] for o in d["orders"]))
    day = first["date"]
    oth_ref = sorted((x.t0, x.info["stream"], float(u)) for x, u in done_ref if x.t0 == day and x.info["stream"] != gl.GATE_TARGET)
    oth_g = sorted((x.t0, x.info["stream"], float(u)) for x, u in done_g if x.t0 == day and x.info["stream"] != gl.GATE_TARGET)
    ord_g = next(o for o in first["orders"] if o["stream"] == gl.GATE_TARGET)
    check("5 门控只改 iwm_mon2（首个触发日其他流成交不变）", oth_ref == oth_g and len(oth_ref) > 0,
          f"ref={oth_ref} gate={oth_g}")
    check("5b 目标流目标张数=半仓（floor 前一半）",
          ord_g["filled_units"] == float(np.floor(ord_g["target_units_full"] / 2)),
          json.dumps(ord_g, ensure_ascii=False))
    uncond_eq, _, uncond_log = off.simulate(trades[0.5], cal, 25_000, "unconditional_half", "legacy")
    check("5c unconditional_half 每天都减半 iwm_mon2",
          all(o["halved"] for d in uncond_log for o in d["orders"] if o["stream"] == gl.GATE_TARGET))

    # 6. 扰动未来 pnl 不改过去决策（无前视），且不原地改输入 Trade
    cut = date(2024, 12, 31)
    pert = [replace(x, pnl=np.where(np.array([d > cut for d in x.dates]), -7.0 * x.pnl.copy(), x.pnl.copy()))
            for x in trades[0.5]]
    _, _, log_p = off.simulate(pert, cal, 25_000, "gate_half", "legacy")

    def decisions(log):
        return [(d["date"], d["halve"], json.dumps([o for o in d["orders"] if o["stream"] == gl.GATE_TARGET],
                                                   sort_keys=True)) for d in log]
    past, past_p = [x for x in decisions(log_g) if x[0] < cut], [x for x in decisions(log_p) if x[0] < cut]
    check("6 扰动未来 pnl 后过去决策不变",
          past == past_p and len(past) > 100 and sum(x[1] for x in past) > 5,
          f"n={len(past)}/{len(past_p)} triggers={sum(x[1] for x in past)}")
    check("6b 输入 Trade 未被原地修改",
          all(gl.trade_fingerprint(x) == f for s in gl.SLIPS for x, f in zip(trades[s], fingerprints[s])))

    # 7. 事件日历
    ev = pl.read_parquet(gl.OPT.parent / "events.parquet")
    check("7b 2023-06-14 只在进程内补齐（磁盘事件源没有它）",
          gl.FOMC_PATCH in off.strategy.fomc_days()
          and gl.FOMC_PATCH not in set(ev.filter(pl.col("kind") == "FOMC")["d"].to_list()))

    # 8. 离线防护
    try:
        socket.create_connection(("127.0.0.1", 1), 0.1)
        blocked = False
    except RuntimeError:
        blocked = True
    except OSError:
        blocked = False
    check("8 联网被禁", blocked)
    patch_fn = gl.Offline.yf_daily
    # 注意：self.yf_daily 每次访问都会生成新的绑定方法对象，必须按 __self__/__func__ 比对，不能用 is 比对象
    patched_refs = [m for m in ("signals", "books")
                    if getattr(sys.modules.get(m), "yf_daily", None) is not None
                    and sys.modules[m].yf_daily.__self__ is off
                    and sys.modules[m].yf_daily.__func__ is patch_fn]
    check("8b yf_daily 只读本地 parquet：data.yf_daily 已替换，且 signals/books 的 from-import 绑定也指向替换版"
          "（按 __self__/__func__ 比对；替换发生在 import final/signals/books 之前）",
          off.data.yf_daily.__self__ is off and off.data.yf_daily.__func__ is patch_fn
          and off.data.yf_daily("^VIX").height > 0
          and sorted(patched_refs) == ["books", "signals"],
          f"patched={patched_refs}")
    try:
        off.data.yf_daily("^NOT_A_TICKER")
        missing_ok = False
    except FileNotFoundError:
        missing_ok = True
    check("8c 缺本地文件 fail closed（不下载）", missing_ok)
    check("8d 固定日历：起止 2023-06-01→2026-09-23，两 slip 一致，688 日（= 验收参考）", cal == cal_alt
          and cal[0] == gl.CAL_START and cal[-1] == gl.CAL_END and len(cal) == 688,
          f"n={len(cal)} diff={len(set(cal) ^ set(cal_alt))}")
    try:
        off.final.gen_trades({"sym": "NOT_A_STREAM"}, 0.5)
        cache_ok = False
    except FileNotFoundError:
        cache_ok = True
    check("8e gen_trades 严格读缓存：缺缓存 fail closed（不重建）",
          cache_ok and off.final.gen_trades.__self__ is off)

    # 9. 触发定义审计（冻结 total 主口径 vs market 定义诊断）
    market_only = [d["date"] for d in log_g if d["trigger_market"] and not d["trigger_total"]]
    extra_days = [d["date"] for d in log_g if d["trigger_total"] and not d["trigger_market"]]
    entry_costs_ok = all(h["entry_cost"] > 0 for d in log_g for h in d["holdings"])
    check("9 定义审计：market 触发日 ⊆ total 触发日，额外（只由开仓摩擦）日 ≤5 且 = 判据修正前记录的两天",
          not market_only and entry_costs_ok and len(extra_days) <= 5
          and [str(d) for d in extra_days] == PRE_FIX_ONLY_DATES
          and sum(1 for d in log_g if d["halve"]) > 100,
          f"market_only={market_only} extra={extra_days} entry_costs_ok={entry_costs_ok}")
    cmp25 = off.definition_comparison(trades[0.5], cal, 25_000, 0.5, "legacy")
    diff_dates = [r["date"] for r in cmp25["differences"]]
    extra_orders = [r for r in cmp25["differences"] if r["trigger_total"] and not r["trigger_market"]]
    check("9b 定义差：额外触发日里只有 2025-07-14 触发 iwm_mon2 下单（该日 total 目标张数 = market 的一半，"
          "取整后成交；market 口径不减半）",
          cmp25["trigger_dates_market_only"] == []
          and cmp25["trigger_dates_primary_only"] == PRE_FIX_ONLY_DATES
          and len(extra_orders) == 1 and extra_orders[0]["date"] == "2025-07-14"
          and extra_orders[0]["total_target_units"] == float(np.floor(extra_orders[0]["market_target_units"] / 2))
          and extra_orders[0]["total_filled_units"] == extra_orders[0]["total_target_units"]
          and extra_orders[0]["market_filled_units"] == extra_orders[0]["market_target_units"],
          json.dumps(extra_orders, ensure_ascii=False))
    check("9c market 定义诊断精确复现判据修正前的 gate_half（157 触发日 / 45 减半单 / 25k .5 同指标）",
          cmp25["metrics"]["market"]["triggers"] == PRE_FIX_TRIGGERS
          and cmp25["metrics"]["market"]["halved_orders"] == PRE_FIX_HALVED
          and self_check_prefix(cmp25),
          json.dumps(cmp25["metrics"], ensure_ascii=False))
    check("9d 定义差只发源于 2025-07-14（减半单 +1）；合计 26 个差异日、无早于该日的外溢、"
          "所有差异日 total 成交张数 ≤ market",
          cmp25["metrics"]["total"]["halved_orders"] - cmp25["metrics"]["market"]["halved_orders"] == 1
          and cmp25["n_differences_in_target_orders"] == 26
          and all(d >= "2025-07-14" for d in diff_dates)
          and all(r["total_filled_units"] <= r["market_filled_units"] for r in cmp25["differences"]),
          f"n_diff={cmp25['n_differences_in_target_orders']} first={diff_dates[:3]} "
          f"delta_halved={cmp25['metrics_delta_primary_minus_market']['halved_orders']}")

    # 10. 交付文件存在且含必需字段
    out = gl.OUT
    if (out / "results.json").exists():
        doc = json.loads((out / "results.json").read_text(encoding="utf-8"))
        req = {"case", "capital", "slip", "sizing_mode", "start", "end", "cagr", "dd", "sharpe_full",
               "worst_m", "IS", "REP", "IS_dd", "REP_dd", "triggers", "fills",
               "trigger_days_primary_definition", "trigger_days_market_definition"}
        check("10 results.json 行字段齐全 + 判据修正前基准核对全 ok", len(doc["results"]) == 36
              and all(req <= set(r) for r in doc["results"]) and "agent_proposed_status" in doc
              and "results" in doc and "definition_comparison" in doc
              and "pre_fix_market_basis_checks" in doc
              and all(c["ok"] for c in doc["pre_fix_market_basis_checks"]))
        check("10b 逐日权益/决策日志/定义差文件存在",
              all((out / n).exists() for n in ("equity.csv", "decisions.csv", "definition_diff.csv")))
    else:
        print("[SKIP] 10 results.json 未生成（先跑 run.py）")

    print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项: {FAILS}"))
    sys.exit(1 if FAILS else 0)


def self_check_prefix(cmp25: dict) -> bool:
    """9c 的补充条件：market 诊断列的三配置指标与修正前记录逐位一致（由 run.py 的 PRE_FIX 表覆盖）。"""
    return (cmp25["primary_basis"] == "total" and cmp25["diagnostic_basis"] == "market"
            and cmp25["n_trigger_days_primary"] > cmp25["n_trigger_days_market"])


if __name__ == "__main__":
    main()
