"""U 口径重测 试错表第 1、2 行：多收益源第一轮（M1 / M3 + B4 拿出 10% / 20%）与 B4 叠加层（微型期货 delta 对冲、周二→周四分时仓）。

档位：笔记当年对照的 B4 / B4X + 现行默认 B4G / B4XG（U 口径，$25k / $100k / $1M × slip 0.5 / 1.0 共 6 个条件）。
对照：同一档位的基线；同 alpha 留现金（只缩小期权定仓、不买 ETF）。
变体（全部沿用原预注册，不加新参数）
  alpha 族  ETF 模块 M1_126 / M1_63 / M1_252 / M3_15 / M3_20 / 两者各半（M1_126 + M3_15），alpha ∈ {10%, 20%}；cash10 / cash20 为留现金对照。
  X2        h ∈ {0.5, 1.0} 的微型期货 delta 对冲（M2K / MES，ETF 复权收盘代理；成本 slip 0.5 → $0.85 + 1 tick，slip 1.0 → $1.70 + 2 tick）。
  X3        周二→周四分时仓：X3_spy（100% SPY）、X3_basket（M1 被动权重篮子）。
M2 配对（原计划因缺借券记录取消）、M5 条件买波动（缺同步期权盘口）不在本脚本里，见报告。
输出 out/u2_i3_a.csv（逐条件逐变体）。用法：python u2_i3_a.py
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import polars as pl

import common as C
import u2_i3_eng as E

TIERS = ("B4", "B4X", "B4G", "B4XG")
ALPHAS = (0.10, 0.20)
MODS = {"M1_126": lambda P: E.M1(P, 126, name="M1_126"), "M1_63": lambda P: E.M1(P, 63, name="M1_63"),
        "M1_252": lambda P: E.M1(P, 252, name="M1_252"), "M3_15": lambda P: E.M3(P, 1.5, name="M3_15"),
        "M3_20": lambda P: E.M3(P, 2.0, name="M3_20")}


def row(tier, var, slip, cap, res, **kw):
    m = {k: float(v) for k, v in E.mt(res["eq"]).items()}
    a = res["aux"]
    return dict(item=kw.pop("item"), tier=tier, var=var, slip=slip, capital=cap, **m, n=len(res["done"]), **E.etf_stats(res), **E.scen_cols(res), **kw)


def job(a):
    tier, slip = a
    X = E.ctx()
    P = X["P"]
    out = []
    tr, sym, _, _ = E.u_trades(tier, slip)
    dtab = E.delta_table(tr, sym)
    for cap in (25_000, 100_000, 1_000_000):
        out.append(row(tier, "base", slip, cap, E.run_tier(tier, slip, cap), item=0))
        for al in ALPHAS:
            out.append(row(tier, f"cash{int(al * 100)}", slip, cap, E.run_tier(tier, slip, cap, alpha=al), item=1))
            for nm, mk in MODS.items():
                out.append(row(tier, f"{nm}@{int(al * 100)}", slip, cap,
                               E.run_tier(tier, slip, cap, alpha=al, modules=[(mk(P), al)]), item=1))
            out.append(row(tier, f"both@{int(al * 100)}", slip, cap,
                           E.run_tier(tier, slip, cap, alpha=al, modules=[(MODS["M1_126"](P), al / 2), (MODS["M3_15"](P), al / 2)]), item=1))
        for h in (0.5, 1.0):
            comm, ticks = E.FUT_COST[slip]
            out.append(row(tier, f"X2_h{h}", slip, cap, E.run_tier(tier, slip, cap, fut=E.Fut(h, dtab, comm, ticks)), item=2))
        out.append(row(tier, "X3_spy", slip, cap, E.run_tier(tier, slip, cap, modules=[(E.TuWe(P, False), 1.0)]), item=2))
        out.append(row(tier, "X3_basket", slip, cap, E.run_tier(tier, slip, cap, modules=[(E.TuWe(P, True), 1.0)]), item=2))
    print("done", tier, slip, flush=True)
    return out


def main():
    jobs = [(t, s) for t in TIERS for s in (0.5, 1.0)]
    with Pool(3) as p:
        rows = [r for rr in p.map(job, jobs, chunksize=1) for r in rr]
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "u2_i3_a.csv")
    print(len(df), "rows")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    main()
