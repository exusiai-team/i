"""U 口径重测 试错表第 3 行：B4 空闲日条件流（急跌回补 X4、月末 X5、月末且只在周二 / 周三 X6）。

交易池：multi_engine_research/out/x4_trades_{IWM,SPY,QQQ}_{slip}.pkl（真实 EOD 链、h = 2、持有到期的 put 价差；只读），
先过 U 的到期规则（MIN_0.25%，expiry_rule.adjust）再进账户。入场条件、FOMC 过滤、10% 权益单笔上限、新流排在 B4 各流之后、
B4 没有尾部上限的日子用周一的上限元组（extra_caps），全部照 x4_run.py 原样。档位 B4 / B4X / B4G / B4XG，6 个条件。
候选：X4_main、X4_nb、X5_spy、X5_iwm、X4_nb + X5（两个标的）、X5i（只在该档位没有开仓上限的日子入场）、X6_iwm、X6_spy。
单一事件检查（原笔记的教训）：X5_iwm 去掉 2025-02-27 一笔 / 去掉收益最高 3 笔 / 去掉第一段回撤窗口（2025-02-20 至 03-10）内的全部新单；
X6_iwm 去掉最高 1 笔 / 去掉第一段回撤窗口；X4_nb 去掉第一段回撤窗口。另报 $25k slip 0.5 的分年收益。
输出 out/u2_i3_c.csv（逐条件逐候选）、out/u2_i3_c_trades.csv（每个候选的逐笔明细，slip 0.5）。
"""
from __future__ import annotations

import pickle
from dataclasses import replace
from datetime import date
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import u2_i3_eng as E
import unified as U

MEDIR = C.OUT.parent.parent / "multi_engine_research" / "out"
SYMS = ("IWM", "SPY", "QQQ")
EP1 = (date(2025, 2, 20), date(2025, 3, 10))


def vix():
    d = C.yf_daily("^VIX")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def m3_signals(days):
    X = E.ctx()
    P = E.Panel(("SPY", "QQQ", "IWM"), date(2020, 1, 1), days[-1])
    v = vix()
    out = {}
    for t in days:
        k = E.m3_signal(P, P.ix[t], 1.5)
        if k is not None and v.get(t, 99) <= 30:
            out[t] = P.tickers[k]
    return out


def tom_signals(days, sym):
    d = E.daily("SPY")["date"].to_list()
    ix = {x: i for i, x in enumerate(d)}
    v = vix()
    out = {}
    for t in days:
        i = ix[t]
        if i + 2 < len(d) and d[i + 2].month != t.month and d[i + 1].month == t.month and v.get(t, 99) <= 30:
            out[t] = sym
    return out


def x6_signals(days, sym):
    d = E.daily("SPY")["date"].to_list()
    off = {}
    for i, t in enumerate(d):
        j = i
        while j < len(d) and d[j].month == t.month:
            j += 1
        if j < len(d) and 1 <= j - i <= 4:
            off[t] = j - i
    v = vix()
    return {t: sym for t in days if t in off and t.weekday() in (1, 2) and v.get(t, 99) <= 30}


def fomc_ok(S, tr):
    return not any(tr.t0 < d <= tr.legs[0].exp for d in S.fomc_days())


def pool(slip):
    S = E.TR._lib().S
    out = {}
    for s in SYMS:
        trs = pickle.loads((MEDIR / f"x4_trades_{s}_{slip}.pkl").read_bytes())
        out[s] = [replace(x, info={**x.info, "w": 1.0, "extra": True, "stream": f"x_{s}"}) for x in trs]
    sym = {f"x_{s}": s for s in SYMS}
    allx = [x for s in SYMS for x in out[s]]
    adj = ER.adjust(allx, sym, slip, E.U.EXPIRY)
    k = 0
    res = {}
    for s in SYMS:
        res[s] = adj[k:k + len(out[s])]
        k += len(out[s])
    return res, sym, S


def pick(T, sig, S, variant):
    return [x for s in SYMS for x in T[s] if x.info["variant"] == variant and sig.get(x.t0) == s and fomc_ok(S, x)]


def selectors(T, S, days, tier_caps):
    idle = tuple(wd for wd in (1, 2, 3) if wd not in tier_caps)
    s4 = m3_signals(days)
    t5 = {s: tom_signals(days, s) for s in ("SPY", "IWM")}
    x6 = {s: x6_signals(days, s) for s in ("SPY", "IWM")}
    sel = {}
    sel["X4_main"] = pick(T, s4, S, "X4_main")
    sel["X4_nb"] = pick(T, s4, S, "X4_nb")
    sel["X5_spy"] = pick(T, t5["SPY"], S, "X4_nb")
    sel["X5_iwm"] = pick(T, t5["IWM"], S, "X4_nb")
    sel["X4nb+X5"] = sel["X4_nb"] + sel["X5_spy"] + sel["X5_iwm"]
    sel["X5i"] = [x for x in sel["X5_iwm"] if x.t0.weekday() in idle]
    sel["X6_iwm"] = pick(T, x6["IWM"], S, "X4_nb")
    sel["X6_spy"] = pick(T, x6["SPY"], S, "X4_nb")
    ev = date(2025, 2, 27)
    top3 = {x.t0 for x in sorted(sel["X5_iwm"], key=lambda x: -x.total / x.risk)[:3]}
    top1 = {x.t0 for x in sorted(sel["X6_iwm"], key=lambda x: -x.total / x.risk)[:1]}
    inep = lambda x: EP1[0] <= x.t0 <= EP1[1]  # noqa: E731
    sel["X5_iwm_no0227"] = [x for x in sel["X5_iwm"] if x.t0 != ev]
    sel["X5_iwm_dropTop3"] = [x for x in sel["X5_iwm"] if x.t0 not in top3]
    sel["X5_iwm_noEp1"] = [x for x in sel["X5_iwm"] if not inep(x)]
    sel["X6_iwm_dropTop1"] = [x for x in sel["X6_iwm"] if x.t0 not in top1]
    sel["X6_iwm_noEp1"] = [x for x in sel["X6_iwm"] if not inep(x)]
    sel["X4_nb_noEp1"] = [x for x in sel["X4_nb"] if not inep(x)]
    return sel


def years(eq):
    e = eq.with_columns(y=pl.col("date").dt.year())
    v = e["equity"].to_numpy()
    prev = np.concatenate([[1.0], v[:-1]])
    e = e.with_columns(prev=pl.Series(prev))
    g = e.group_by("y").agg(pl.col("prev").first(), pl.col("equity").last()).sort("y")
    return {f"y{y}": b / a - 1 for y, a, b in g.iter_rows()}


def job(a):
    tier, slip = a
    X = E.ctx()
    T, sym, S = pool(slip)
    _, _, _, caps = E.u_trades(tier, slip)
    xcaps = {wd: caps[0] for wd in range(5) if wd not in caps}
    sel = selectors(T, S, X["days"], caps)
    rows, trows = [], []
    for cap in (25_000, 100_000, 1_000_000):
        b = E.run_tier(tier, slip, cap)
        mb = {k: float(v) for k, v in E.mt(b["eq"]).items()}
        rows.append(dict(tier=tier, var="base", slip=slip, capital=cap, **mb, offered=0, filled=0, **E.scen_cols(b), **years(b["eq"])))
        for nm, xs in sel.items():
            r = E.run_tier(tier, slip, cap, extra=xs, extra_sym=sym, extra_caps=xcaps)
            m = {k: float(v) for k, v in E.mt(r["eq"]).items()}
            fl = [(t, u) for t, u in r["done"] if t.info.get("extra")]
            rows.append(dict(tier=tier, var=nm, slip=slip, capital=cap, **m, offered=len(xs), filled=len(fl), **E.scen_cols(r), **years(r["eq"])))
            if slip == 0.5 and cap == 25_000:
                for t, u in fl:
                    trows.append(dict(tier=tier, var=nm, t0=t.t0, stream=t.info["stream"], units=u, ror=t.total / t.risk, pnl=u * t.total))
    print("done", tier, slip, flush=True)
    return rows, trows


def main():
    jobs = [(t, s) for t in ("B4", "B4X", "B4G", "B4XG") for s in (0.5, 1.0)]
    with Pool(3) as p:
        res = p.map(job, jobs, chunksize=1)
    pl.DataFrame([r for rr, _ in res for r in rr]).write_csv(C.OUT / "u2_i3_c.csv")
    pl.DataFrame([r for _, tt in res for r in tt]).write_csv(C.OUT / "u2_i3_c_trades.csv")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    main()
