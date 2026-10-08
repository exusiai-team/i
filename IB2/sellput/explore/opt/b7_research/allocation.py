"""阶段 3 前置检验（J1）：当日新单的联合分配，只在 FIFO 被尾部预算/额度削减的日子（binding）介入。

动作集合 = 当日已有的交易流新单（不加流、不加总杠杆）；约束 = 原场景 × 原尾部上限、max_util 额度、整数张、
单流目标上限（= FIFO 下这笔不受约束时的张数）。目标 = max Σ est_k × risk_k × u_k（est：每美元风险的预期最终损益）。
est 只用决策日前已经完整成熟（最后一个损益日 < 决策日）的同流历史交易，按流收缩到全体均值（低维，禁止因子搜索）；
成熟样本不足 MIN_N 的流不参与、整日回退 FIFO，并统计回退比例。
LP 松弛（linprog）只给**当次分配目标**的上界并记录 gap，不是全样本 Calmar 上界；milp 失败按登记规则回退 FIFO。

screen 模式：沿基线路径执行 FIFO，逐个 binding 日记录“MILP 分配 − FIFO 分配”的事后损益差（单次决策边际价值），
供时间顺序的前向检验；只有它在扣费后、非单一事件驱动地为正，才值得跑完整 24 条件回测。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]

from tail import cap_units, shocked, unit_payoff  # noqa: E402

MIN_N = 20
SHRINK = 20


class Estimator:
    """按流的每美元风险最终损益均值，向全体均值收缩；只看 last_date < t 的交易。"""

    def __init__(self, trades):
        self.rows = sorted(((tr.dates[-1], tr.info["stream"], tr.total / tr.risk) for tr in trades), key=lambda x: x[0])

    def at(self, t):
        per, allv = {}, []
        for d, s, v in self.rows:
            if d >= t:
                break
            per.setdefault(s, []).append(v)
            allv.append(v)
        if not allv:
            return {}
        g = float(np.mean(allv))
        return {s: ((len(v) * float(np.mean(v)) + SHRINK * g) / (len(v) + SHRINK), len(v)) for s, v in per.items()}


def solve(values, risks, pays, book, caps, eq, room, targets, extra=()):
    """max Σ values_k u_k；s.t. 每个 pay<0 的情景 book_s + Σ u_k pay_ks ≥ −cap_s·eq，Σ u_k risk_k ≤ room，0 ≤ u_k ≤ target_k 整数。
    extra：附加 (行, 上限)，用于 J1s 的浅跌护栏。返回 (整数解, 整数目标值, LP 界)；失败返回 None。"""
    n = len(values)
    A, ub = [list(r) for r, _ in extra], [b for _, b in extra]
    for s in range(len(caps)):
        row = [-pays[k][s] for k in range(n)]
        if max(row) <= 0:
            continue
        A.append(row)
        ub.append(max(caps[s] * eq + book[s], 0.0))     # 旧仓已超上限：该情景下亏的新单只能为 0（与 cap_units 同）
    A.append(list(risks))
    ub.append(room)
    A, ub = np.array(A, float), np.array(ub, float)
    c = -np.asarray(values, float)
    bnd = Bounds(np.zeros(n), np.asarray(targets, float))
    lp = linprog(c, A_ub=A, b_ub=ub, bounds=list(zip(np.zeros(n), targets)), method="highs")
    r = milp(c, constraints=LinearConstraint(A, -np.inf, ub), integrality=np.ones(n), bounds=bnd)
    if r.status != 0 or r.x is None or lp.status != 0:
        return None
    x = np.round(r.x)
    if (A @ x > ub + 1e-6).any():
        return None
    return x, float(-(c @ x)), float(-lp.fun)


def portfolio_j1(trades, cal, risk_frac, capital, spot, sym_of, scen, caps, max_util=1.0, mode="screen", log=None,
                 start=None, shallow_guard=False, extra_scen=(), extra_caps=None):
    """tail.portfolio_tail 的拷贝 + binding 日联合分配钩子。mode="screen" 执行 FIFO 并记录；mode="run" 执行 MILP。
    start：此日期前一律 FIFO（前向检验的初始训练期）。
    shallow_guard（J1s）：新单在每个 SHALLOW 情景的到期亏损不得超过当天 FIFO 分配的亏损（不把深跌风险挪成浅跌风险）。"""
    est = Estimator(trades)
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    open_pos, rows, done, cut = [], [], [], 0
    stats = {"binding_days": 0, "fallback_days": 0, "solver_fail": 0, "changed_days": 0}
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        sh = book = None
        if day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        sh2 = book2 = None
        if extra_scen and todays:                       # J3：账本级浅跌上限，每天生效（跨日累积也受约束）
            sh2 = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, extra_scen)
            book2 = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                         for tr, u, _ in open_pos) for x in sh2]
        # FIFO（与 portfolio_tail 同；J3 时再过浅跌上限）
        fifo, bk, us_, n_cut, targets, pays = [], None if book is None else list(book), used, 0, [], []
        bk2, pays2 = None if book2 is None else list(book2), []
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - us_
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            targets.append(max(float(u), 0.0))
            pay = pay2 = None
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                v = cap_units(u, pay, bk, day_caps, eq)
                n_cut += v < u
                u = v
            if sh2 is not None:
                s = sym_of[tr.info["stream"]]
                pay2 = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh2]
                v = cap_units(u, pay2, bk2, extra_caps, eq)
                n_cut += v < u
                u = v
            pays.append(pay)
            pays2.append(pay2)
            fifo.append(max(float(u), 0.0))
            if u > 0:
                if pay is not None:
                    bk = [b + u * p for b, p in zip(bk, pay)]
                if pay2 is not None:
                    bk2 = [b + u * p for b, p in zip(bk2, pay2)]
                us_ += u * tr.risk
        alloc = fifo
        if n_cut and sh is not None and len(todays) > 1:
            stats["binding_days"] += 1
            e = est.at(t)
            ok = start is None or t >= start
            vals = [e.get(tr.info["stream"]) for tr in todays]
            if not ok or any(v is None or v[1] < MIN_N for v in vals):
                stats["fallback_days"] += 1
            else:
                # 单流上限 = 不受尾部约束时的目标张数（room 用当日开始时的额度）
                room0 = max_util * eq - used
                tg = [float(np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)) for tr in todays]
                extra = ()
                if shallow_guard:
                    shs = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, SHALLOW)
                    extra = []
                    for x in shs:
                        row = [-unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]]) for tr in todays]
                        extra.append((row, float(sum(r * f for r, f in zip(row, fifo))) + 1e-9))
                if sh2 is not None:
                    extra = list(extra) + [([-p[j] for p in pays2], max(extra_caps[j] * eq + book2[j], 0.0))
                                           for j in range(len(sh2))]
                sol = solve([v[0] * tr.risk for v, tr in zip(vals, todays)], [tr.risk for tr in todays], pays, book,
                            day_caps, eq, room0, tg, extra)
                if sol is None:
                    stats["solver_fail"] += 1
                else:
                    x, obj, lpb = sol
                    fifo_obj = sum(v[0] * tr.risk * u for v, tr, u in zip(vals, todays, fifo))
                    if log is not None:
                        log.append({"date": t, "equity": eq, "n": len(todays), "fifo_obj": fifo_obj, "milp_obj": obj, "lp_bound": lpb,
                                    "gap": (lpb - obj) / max(abs(lpb), 1e-9),
                                    "realized_diff": float(sum((xi - fi) * tr.total for xi, fi, tr in zip(x, fifo, todays))),
                                    "units_fifo": float(sum(fifo)), "units_milp": float(x.sum()),
                                    "risk_fifo": float(sum(f * tr.risk for f, tr in zip(fifo, todays))),
                                    "risk_milp": float(sum(xi * tr.risk for xi, tr in zip(x, todays))),
                                    "mature": max(tr.dates[-1] for tr in todays),
                                    "streams": ",".join(tr.info["stream"] for tr in todays)})
                    if not np.allclose(x, fifo):
                        stats["changed_days"] += 1
                    if mode == "run":
                        alloc = [float(v) for v in x]
        cut += n_cut
        for tr, u in zip(todays, alloc):
            if u <= 0:
                continue
            day_pnl += u * tr.pnl[0]
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    import polars as pl
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut, stats


SHALLOW = ((0.015, 0.01), (0.03, 0.02), (0.045, 0.03))      # 浅跌检查情景（IWM, SPY），不参与定仓


def run_main(shallow_guard=False):
    """J1 完整回测：24 条件，执行 MILP 分配（前 12 个月 FIFO）；对基线判定、对 F2 前沿比较、原情景与浅跌情景下账本最坏值。
    shallow_guard=True 即 J1s，输出 j1s_*。"""
    label = "j1s" if shallow_guard else "j1"
    import csv
    import datetime as dt
    import json
    from collections import Counter
    import tail
    from frontier import compare_to_frontier
    from run_audit import OUT, Ctx, gl, verdict, write_csv
    cx = Ctx(need_prot=False)
    S = cx.S
    start = dt.date(cx.cal[0].year + 1, cx.cal[0].month, 1)
    base = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): {**r, "cagr": float(r["cagr"]), "dd": float(r["dd"])}
            for r in csv.DictReader((OUT / "baseline_fullcal.csv").open(encoding="utf-8"))}
    fr = list(csv.DictReader((OUT / "frontier_rows.csv").open(encoding="utf-8")))
    rows, mix = [], {}
    for c in cx.conditions():
        tier, basis, slip, cap = c
        eq, done, cut, stats = portfolio_j1(cx.trades(*c[:3]), cx.cal, gl.RISK_FRAC, cap, cx.spot, cx.sym, S.tail_scen(tier),
                                            S.TAIL_CAP[tier], mode="run", start=start, shallow_guard=shallow_guard)
        b = cx.run(*c)
        m = cx.metrics(eq, cap)
        curve = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
        bcurve = dict(zip(b["eq"]["date"].to_list(), b["eq"]["equity"].to_list()))
        wds = set(S.TAIL_CAP[tier]) if isinstance(S.TAIL_CAP[tier], dict) else None
        worst = tail.book_worst(done, cx.cal, cx.spot, cx.sym, S.tail_scen(tier), curve, wds)
        bworst = tail.book_worst(b["done"], cx.cal, cx.spot, cx.sym, S.tail_scen(tier), bcurve, wds)
        sh = tail.book_worst(done, cx.cal, cx.spot, cx.sym, SHALLOW, curve)
        bsh = tail.book_worst(b["done"], cx.cal, cx.spot, cx.sym, SHALLOW, bcurve)
        front = [(float(r["scale"]), float(r["cagr"]), float(r["dd"])) for r in fr
                 if (r["tier"], r["basis"], float(r["slip"]), int(r["capital"])) == c]
        fx = compare_to_frontier(m, front)
        rows.append({"tier": tier, "basis": basis, "slip": slip, "capital": cap, **m, "cuts": cut, "trades": len(done), **stats,
                     "base_cagr": base[c]["cagr"], "base_dd": base[c]["dd"],
                     "tail_worst_min": min(worst), "base_tail_worst_min": min(bworst),
                     "tail_worst_vs_base_max": max(w - bw for w, bw in zip(worst, bworst)) * -1,
                     "shallow_worst": json.dumps([round(x, 5) for x in sh]), "base_shallow_worst": json.dumps([round(x, 5) for x in bsh]),
                     "shallow_deeper_pp": max((bw - w) * 100 for w, bw in zip(sh, bsh)),
                     "front_dominated": fx["dominated"], "front_gap_cagr_pp": fx["gap_cagr_pp"], "front_gap_dd_pp": fx["gap_dd_pp"]})
        if c[1:] == ("readme", 0.5, 25000):
            def by_stream(d):
                k = Counter()
                for tr, u in d:
                    if tr.t0 >= start:
                        k[tr.info["stream"]] += u * tr.risk / bcurve.get(tr.t0, cap)
                return k
            a, bb = by_stream(done), by_stream(b["done"])
            mix[tier] = {s: {"j1_risk_sum_eq": a[s], "base_risk_sum_eq": bb[s]} for s in sorted(set(a) | set(bb))}
        print(c, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in rows[-1].items()
                  if k in ("cagr", "dd", "base_cagr", "base_dd", "tail_worst_min", "base_tail_worst_min", "shallow_deeper_pp",
                           "front_dominated", "front_gap_cagr_pp", "changed_days", "fallback_days")})
    write_csv(OUT / f"{label}_run_rows.csv", rows)
    ver = verdict(rows, base)
    out = {"verdict": ver, "mix_readme": mix, "start": str(start)}
    (OUT / f"{label}_run_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(ver, indent=1, default=str))
    print(json.dumps(mix, indent=1))


def screen_main():
    """24 条件 screen：沿基线路径（FIFO 执行）记录 binding 日 MILP − FIFO 的事后损益差；前 12 个月只训练。"""
    import datetime as dt
    import json
    import statistics as st
    from collections import defaultdict
    from run_audit import OUT, Ctx, gl, write_csv
    cx = Ctx(need_prot=False)
    S = cx.S
    start = dt.date(cx.cal[0].year + 1, cx.cal[0].month, 1)
    res, rows = {}, []
    for c in cx.conditions():
        tier = c[0]
        log = []
        eq, _, cut, stats = portfolio_j1(cx.trades(*c[:3]), cx.cal, gl.RISK_FRAC, c[3], cx.spot, cx.sym, S.tail_scen(tier),
                                         S.TAIL_CAP[tier], mode="screen", log=log, start=start)
        b = cx.run(*c)
        assert float((eq["equity"] - b["eq"]["equity"]).abs().max()) == 0.0 and cut == b["cut"]
        q = defaultdict(float)
        for r in log:
            q[f"{r['date'].year}Q{(r['date'].month - 1) // 3 + 1}"] += r["realized_diff"] / r["equity"]
        pos = [r["realized_diff"] / r["equity"] for r in log]
        tot = sum(pos)
        res["|".join(map(str, c))] = {**stats, "logged": len(log), "changed": sum(abs(r["units_milp"] - r["units_fifo"]) > 0
                                                                              or abs(r["risk_milp"] - r["risk_fifo"]) > 1e-9 for r in log),
                                      "sum_pct_equity": tot * 100, "q_pos": sum(v > 0 for v in q.values()),
                                      "q_neg": sum(v < 0 for v in q.values()),
                                      "top1_abs_share": max((abs(x) for x in pos), default=0) / max(sum(abs(x) for x in pos), 1e-12),
                                      "sum_ex_top1_pct": (tot - max(pos, key=abs, default=0)) * 100,
                                      "median_gap": st.median([r["gap"] for r in log]) if log else None,
                                      "max_gap": max((r["gap"] for r in log), default=None),
                                      "median_dunits": st.median([r["units_milp"] - r["units_fifo"] for r in log]) if log else None,
                                      "median_drisk_pct": st.median([(r["risk_milp"] / r["risk_fifo"] - 1) * 100 for r in log
                                                                     if r["risk_fifo"] > 0]) if log else None}
        for r in log:
            rows.append({"cond": "|".join(map(str, c)), **{k: (str(v) if k in ("date", "mature") else v) for k, v in r.items()}})
        print(c, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in res["|".join(map(str, c))].items()},
                            default=int))
    if rows:
        write_csv(OUT / "j1_screen_rows.csv", rows)
    (OUT / "j1_screen_summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
