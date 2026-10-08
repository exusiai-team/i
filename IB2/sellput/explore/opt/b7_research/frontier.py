"""阶段 2（2026-09-29 重审）：回撤机制归因 + 真实重新定仓的同风险前沿 + 旧仓净持有价值。

前沿 = 同一 B4/B4X 规则，只把 risk_frac 乘 s（原场景、原尾部上限、整数张、原费用、完整日历），逐条件重跑 accounting.simulate；
不线性缩放最终净值。候选（纠错后的可执行保护组合、G6）与同条件前沿比：直接支配 = 前沿上某点年化不低且回撤不深；
插值只在前沿覆盖的范围内做，超出范围标“无法匹配”，不外推。
"""
from __future__ import annotations

import csv
import json
import statistics as st
from collections import defaultdict

import numpy as np

from run_audit import OUT, README, B, Ctx, ac, gl, write_csv

SCALES = tuple(round(x, 2) for x in np.arange(0.40, 1.301, 0.05))


def _interp(xs, ys, x):
    """xs 升序；x 超出 [xs0, xs-1] 返回 None。"""
    if x < xs[0] - 1e-12 or x > xs[-1] + 1e-12:
        return None
    return float(np.interp(x, xs, ys))


def compare_to_frontier(cand, front):
    """cand: {cagr, dd}；front: [(s, cagr, dd)]。dd 为负数。"""
    dom = any(c >= cand["cagr"] - 1e-12 and d >= cand["dd"] - 1e-12 for _, c, d in front)
    by_dd = sorted(front, key=lambda x: -x[2])            # 回撤由浅到深
    xs = [-d for _, _, d in by_dd]
    ys = [c for _, c, _ in by_dd]
    # 前沿在回撤维度上不一定单调（整数张）：用上包络——同回撤以下可达的最高年化
    env = np.maximum.accumulate(ys)
    c_at = _interp(xs, env, -cand["dd"])
    by_c = sorted(front, key=lambda x: x[1])
    xs2 = [c for _, c, _ in by_c]
    ys2 = [-d for _, _, d in by_c]
    env2 = np.minimum.accumulate(ys2[::-1])[::-1]         # 年化不低于 x 时可达的最浅回撤
    d_at = _interp(xs2, env2, cand["cagr"])
    return {"dominated": dom, "front_cagr_at_dd": c_at, "front_dd_at_cagr": None if d_at is None else -d_at,
            "gap_cagr_pp": None if c_at is None else (cand["cagr"] - c_at) * 100,
            "gap_dd_pp": None if d_at is None else (-cand["dd"] - d_at) * 100}


CAP_SCALES = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 1.0)
GRID2 = tuple(round(x, 2) for x in np.arange(0.60, 1.201, 0.05))


def frontier(cx):
    """两类简单降风险：只缩 risk_frac（原上限），以及 risk_frac × 尾部上限同时收紧（上限只收不放）。"""
    rows = []
    grid = [(s, 1.0) for s in SCALES] + [(s, c) for c in CAP_SCALES if c < 1.0 for s in GRID2]
    for c in cx.conditions():
        for s, cs in grid:
            r = cx.run(*c, risk_frac=gl.RISK_FRAC * s, cap_scale=cs)
            m = cx.metrics(r["eq"], c[3])
            rows.append({"tier": c[0], "basis": c[1], "slip": c[2], "capital": c[3], "scale": s, "cap_scale": cs,
                         "cagr": m["cagr"], "dd": m["dd"], "sharpe": m["sharpe"], "cuts": r["cut"], "trades": len(r["done"])})
    return rows


def candidates():
    out = defaultdict(list)
    for r in csv.DictReader((OUT / "accounting_rows.csv").open(encoding="utf-8")):
        out[f"{r['variant']}@{r['budget']}"].append({"tier": r["tier"], "basis": r["basis"], "slip": float(r["slip"]),
                                                     "capital": int(r["capital"]), "cagr": float(r["exec_cagr"]),
                                                     "dd": float(r["exec_dd"])})
    for r in csv.DictReader((OUT.parent / "cand_inv2_G6.csv").open(encoding="utf-8")):
        out["G6"].append({"tier": r["tier"], "basis": r["basis"], "slip": float(r["slip"]), "capital": int(r["capital"]),
                          "cagr": float(r["cagr"]), "dd": float(r["dd"])})
    return out


def attribution(cx, tier, prot=None, budget=0.0, top=5):
    """README 口径：前 top 段非重叠回撤（峰→谷），各流损益按 开仓摩擦 / 持有盯市 / 提前平仓 / 到期结算 拆分，占峰值权益 pp。"""
    r = cx.run(tier, *README, prot=prot or (), budget=budget)
    dates = r["eq"]["date"].to_list()
    v = r["eq"]["equity"].to_numpy()
    ix = {d: i for i, d in enumerate(dates)}
    comp = defaultdict(lambda: np.zeros(len(dates)))
    for group, key in ((r["done"], "stream"), (r["prot_done"], None)):
        for tr, u in group:
            name = tr.info[key] if key else "protection"
            last = len(tr.dates) - 1
            for k, (d, p) in enumerate(zip(tr.dates, tr.pnl)):
                if d not in ix:
                    continue
                kind = ("open" if k == 0 else "expiry" if k == last and tr.exit == "expiry"
                        else "close" if k == last and tr.exit not in ("open",) else "mark")
                comp[(name, kind)][ix[d]] += u * p
    # 回撤段：从创新高到恢复（或样本末）为一段，取谷底最深的 top 段
    peak = np.maximum.accumulate(v)
    dd = v / peak - 1
    eps, i = [], 0
    while i < len(v):
        if dd[i] < 0:
            j = i
            while j < len(v) and dd[j] < 0:
                j += 1
            t = i + int(dd[i:j].argmin())
            eps.append((i - 1 if i > 0 else 0, t, float(dd[t])))
            i = j
        else:
            i += 1
    eps = sorted(eps, key=lambda e: e[2])[:top]
    out = []
    for p, t, d in eps:
        base = v[p]
        parts = {f"{n}|{k}": float(a[p + 1:t + 1].sum() / base * 100) for (n, k), a in comp.items()
                 if abs(a[p + 1:t + 1].sum()) > 1e-9}
        out.append({"peak": str(dates[p]), "trough": str(dates[t]), "dd_pct": d * 100,
                    "parts_pp": dict(sorted(parts.items(), key=lambda x: x[1]))})
    daily = np.diff(np.concatenate([[v[0]], v])) / np.concatenate([[v[0]], v[:-1]])
    worst = []
    for i in np.argsort(daily)[:top]:
        parts = {f"{n}|{k}": float(a[i] / v[i - 1] * 100) for (n, k), a in comp.items() if abs(a[i]) > 1e-9}
        worst.append({"date": str(dates[i]), "ret_pct": float(daily[i] * 100),
                      "parts_pp": dict(sorted(parts.items(), key=lambda x: x[1])[:6])})
    return {"episodes": out, "worst_days": worst}


ROBUST = ("G6", "P3@0.0025", "P4@0.0025", "P3@0.005")
BLOCK, NBOOT = 21, 2000


def _calmar(r, years):
    v = np.cumprod(1 + r, axis=-1)
    cagr = v[..., -1] ** (1 / years) - 1
    dd = (v / np.maximum.accumulate(v, axis=-1) - 1).min(axis=-1)
    return cagr, dd, cagr / -dd


def robustness():
    """未被前沿支配的候选：配对块自助（同一时间块）与逐个抹掉基线前 3 段回撤的脆弱性检查。只作检查，不调参。"""
    import inventory as inv
    import run_inventory2 as ri
    cx = Ctx(need_prot=True)
    cx.off.gen_trades_cached = inv.provider(cx.off, ri.STREAMS)     # G6 需要旧仓路径；交易与缓存逐位一致
    S = cx.S
    fr = list(csv.DictReader((OUT / "frontier_rows.csv").open(encoding="utf-8")))
    summ = json.loads((OUT / "frontier_summary.json").read_text(encoding="utf-8"))
    rng = np.random.default_rng(20260929)
    n = len(cx.cal)
    years = (cx.cal[-1] - cx.cal[0]).days / 365.25
    nb = -(-n // BLOCK)
    starts = rng.integers(0, n - BLOCK + 1, size=(NBOOT, nb))
    idx = (starts[:, :, None] + np.arange(BLOCK)).reshape(NBOOT, -1)[:, :n]
    out, rows = {}, []
    g6_check = []
    for c in cx.conditions():
        tier, basis, slip, cap = c
        base = cx.run(*c)["eq"]
        assert base["date"].to_list() == cx.cal
        bv = base["equity"].to_numpy()
        eps = [(e["peak"], e["trough"]) for e in summ["attribution"][tier]["episodes"][:3]] if c[1:] == README else None
        if eps is None:                                   # 各条件自己的前 3 段回撤
            import frontier as _f  # noqa
            eps = _episodes(cx.cal, bv, 3)
        for name in ROBUST:
            if name == "G6":
                eq, _, _, _ = inv.portfolio_exit(cx.trades(*c[:3]), cx.old_cal, gl.RISK_FRAC, cap, cx.spot, cx.sym,
                                                 S.tail_scen(tier), S.TAIL_CAP[tier], policy=ri.POLICIES["G6"], slip=slip)
                m = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
                cv, last = [], float(cap)
                for d in cx.cal:                          # 831 日历多出的日子无持仓（已核实），权益不变
                    last = m.get(d, last)
                    cv.append(last)
                cv = np.array(cv)
                g6_check.append(cx.metrics(eq, cap))
            else:
                v, b = name.split("@")
                cv = cx.run(*c, prot=cx.prot[(v, slip)], budget=float(b))["eq"]["equity"].to_numpy()
            cm = cx.metrics(pl_frame(cx.cal, cv), cap)
            pts = [r for r in fr if (r["tier"], r["basis"], float(r["slip"]), int(r["capital"])) == c
                   and float(r["dd"]) >= cm["dd"] - 1e-12]
            if not pts:
                rows.append({"cand": name, "tier": tier, "basis": basis, "slip": slip, "capital": cap, "comparator": None})
                continue
            p = max(pts, key=lambda r: float(r["cagr"]))
            fv = cx.run(*c, risk_frac=gl.RISK_FRAC * float(p["scale"]), cap_scale=float(p["cap_scale"]))["eq"]["equity"].to_numpy()
            rc = np.diff(np.concatenate([[cap], cv])) / np.concatenate([[cap], cv[:-1]])
            rf = np.diff(np.concatenate([[cap], fv])) / np.concatenate([[cap], fv[:-1]])
            rb = np.diff(np.concatenate([[cap], bv])) / np.concatenate([[cap], bv[:-1]])
            cc, cd, ccal = _calmar(rc[idx], years)
            fc, fd, fcal = _calmar(rf[idx], years)
            bc, bd, bcal = _calmar(rb[idx], years)
            row = {"cand": name, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                   "comparator": f"s={p['scale']},caps×{p['cap_scale']}", "cand_cagr": cm["cagr"], "cand_dd": cm["dd"],
                   "comp_cagr": float(p["cagr"]), "comp_dd": float(p["dd"]),
                   "boot_p_calmar_gt_comp": float((ccal > fcal).mean()),
                   "boot_dcalmar_comp_p05": float(np.percentile(ccal / fcal - 1, 5)),
                   "boot_dcalmar_comp_p50": float(np.percentile(ccal / fcal - 1, 50)),
                   "boot_dcalmar_comp_p95": float(np.percentile(ccal / fcal - 1, 95)),
                   "boot_p_calmar_gt_base": float((ccal > bcal).mean()),
                   "boot_dcalmar_base_p50": float(np.percentile(ccal / bcal - 1, 50))}
            dates = cx.cal
            for j, (pk, tr) in enumerate(eps):
                pk, tr = str(pk), str(tr)
                mask = np.array([pk < str(d) <= tr for d in dates])
                a = [_calmar(np.where(mask, 0.0, r), years) for r in (rc, rf, rb)]
                row[f"drop_ep{j + 1}"] = f"{pk}->{tr}"
                row[f"drop_ep{j + 1}_dcal_comp"] = float(a[0][2] / a[1][2] - 1)
                row[f"drop_ep{j + 1}_dcal_base"] = float(a[0][2] / a[2][2] - 1)
            rows.append(row)
        print(c, "done")
    write_csv(OUT / "robust_rows.csv", rows)
    for name in ROBUST:
        out[name] = {}
        for tier in B.TIERS:
            rr = [r for r in rows if r["cand"] == name and r["tier"] == tier and r["comparator"]]
            if not rr:
                continue
            out[name][tier] = {
                "matched": len(rr),
                "median_boot_p_calmar_gt_comp": st.median(r["boot_p_calmar_gt_comp"] for r in rr),
                "median_boot_dcal_comp_p05_p50_p95": [st.median(r[f"boot_dcalmar_comp_p{q}"] for r in rr) for q in ("05", "50", "95")],
                "median_boot_p_calmar_gt_base": st.median(r["boot_p_calmar_gt_base"] for r in rr),
                **{f"drop_ep{j}_beats_comp": sum(r[f"drop_ep{j}_dcal_comp"] > 0 for r in rr) for j in (1, 2, 3)},
                **{f"drop_ep{j}_median_dcal_comp": st.median(r[f"drop_ep{j}_dcal_comp"] for r in rr) for j in (1, 2, 3)},
                **{f"drop_ep{j}_median_dcal_base": st.median(r[f"drop_ep{j}_dcal_base"] for r in rr) for j in (1, 2, 3)}}
            print(name, tier, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in out[name][tier].items()}))
    g6 = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): r for r in csv.DictReader((OUT.parent / "cand_inv2_G6.csv").open(encoding="utf-8"))}
    err = max(abs(m["cagr"] - float(g6[c]["cagr"])) + abs(m["dd"] - float(g6[c]["dd"])) for m, c in zip(g6_check, cx.conditions()))
    out["g6_rerun_vs_csv_max_err"] = err
    (OUT / "robust_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("G6 rerun vs csv", err)


HV_CONDS = [(t, "readme", s, c) for t in ("B4", "B4X") for s in (0.5, 1.0) for c in (25000, 1_000_000)]
FEE2 = 1.30
SHRINK = 20          # 收缩：est = 已成熟标签之和 / (n + SHRINK)，即向 0 收缩


def replacement_value(ctx, log):
    """沿基线路径（从不平仓）记录每个“旧仓 × 有新单的日子”：
    hold_adv  = 继续持有到原规则退出的后续损益 − 现在按 close 平仓相对当前 mark 的损益（均为每组美元，含费用）
    gain_new  = 平掉它后今天新单多成交的张数 × 那些新单的最终损益（事后）；net = gain_new − u × hold_adv。
    ratio_old = 旧口径 当前回购市值 / 原权利金（只作对照）。"""
    before = ctx["trial_us"](set())
    for i, tr, u, P, j in ctx["cands"]:
        after = ctx["trial_us"]({i})
        dunits = [a - b for a, b in zip(after, before)]
        gain_new = sum(d * x.total for d, x in zip(dunits, ctx["todays"]))
        hold_adv = float(tr.pnl[j + 1:].sum() - (P["close"][j] - FEE2 - P["mark"][j]))
        mature = max([tr.dates[-1]] + [x.dates[-1] for d, x in zip(dunits, ctx["todays"]) if d > 0])
        log.append({"date": ctx["t"], "stream": tr.info["stream"], "wd": ctx["t"].weekday(), "binding": ctx["binding"],
                    "units": u, "equity": ctx["equity"], "ratio_old": float(-P["mark"][j] / -tr.cost0),
                    "hold_adv": hold_adv, "close_friction": float(P["close"][j] - FEE2 - P["mark"][j]),
                    "dunits_new": float(sum(dunits)), "gain_new": gain_new, "net": gain_new - u * hold_adv,
                    "mature": mature})
    return set()


def walk_forward(log, start_months=12):
    """J2 前置检验：按季度向前，训练标签必须在检验季开始前成熟；按旧仓流收缩估计 net/权益 的均值，估计 > 0 才替换。"""
    import datetime as dt
    ev = sorted((r for r in log if r["binding"] and r["dunits_new"] > 0), key=lambda r: r["date"])
    if not ev:
        return {"events": 0}
    first = ev[0]["date"]
    q = dt.date(first.year + (first.month - 1 + start_months) // 12, (first.month - 1 + start_months) % 12 + 1, 1)
    chosen, total, tested, fallback, by_q = 0, 0.0, 0, 0, []
    while q <= ev[-1]["date"]:
        nq = dt.date(q.year + (q.month + 2) // 12, (q.month + 2) % 12 + 1, 1)
        train = [r for r in ev if r["mature"] < q]
        est = defaultdict(lambda: [0.0, 0])
        for r in train:
            est[r["stream"]][0] += r["net"] / r["equity"]
            est[r["stream"]][1] += 1
        qsum = 0.0
        for r in (r for r in ev if q <= r["date"] < nq):
            tested += 1
            s, k = est.get(r["stream"], (0.0, 0))
            if k == 0:
                fallback += 1
                continue
            if s / (k + SHRINK) > 0:
                chosen += 1
                qsum += r["net"] / r["equity"]
        by_q.append((str(q), float(qsum)))
        total += qsum
        q = nq
    return {"events": len(ev), "tested": tested, "chosen": chosen, "fallback": fallback,
            "realized_net_sum_pct_equity": total * 100, "quarters": by_q,
            "quarters_positive": int(sum(x > 0 for _, x in by_q)), "quarters_negative": int(sum(x < 0 for _, x in by_q))}


def hold_value():
    import inventory as inv
    import run_inventory2 as ri
    cx = Ctx(need_prot=False)
    cx.off.gen_trades_cached = inv.provider(cx.off, ri.STREAMS)
    S = cx.S
    res, allrows = {}, []
    for c in HV_CONDS:
        tier, basis, slip, cap = c
        log = []
        eq, _, _, ex = inv.portfolio_exit(cx.trades(*c[:3]), cx.old_cal, gl.RISK_FRAC, cap, cx.spot, cx.sym, S.tail_scen(tier),
                                          S.TAIL_CAP[tier], policy=lambda ctx: replacement_value(ctx, log), slip=slip)
        b = cx.run(*c, cal=cx.old_cal)["eq"]
        assert ex == 0 and float((eq["equity"] - b["equity"]).abs().max()) == 0.0
        bind = [r for r in log if r["binding"]]
        pos = [r for r in bind if r["dunits_new"] > 0]
        ra = np.array([r["ratio_old"] for r in bind]) if bind else np.array([])
        ha = np.array([r["hold_adv"] / r["units"] / 1 for r in bind]) if bind else np.array([])
        key = f"{tier}|{basis}|{slip}|{cap}"
        res[key] = {"obs": len(log), "binding_obs": len(bind), "replacement_frees_units": len(pos),
                    "hold_adv_per_unit_median": float(np.median([r["hold_adv"] for r in log])),
                    "hold_adv_positive_share": float(np.mean([r["hold_adv"] > 0 for r in log])),
                    "close_friction_per_unit_median": float(np.median([r["close_friction"] for r in log])),
                    "spearman_ratio_old_vs_hold_adv": float(_spearman(ra, ha)) if len(ra) > 2 else None,
                    "net_positive_share_when_frees": float(np.mean([r["net"] > 0 for r in pos])) if pos else None,
                    "net_sum_pct_equity_if_all_replaced": float(sum(r["net"] / r["equity"] for r in pos) * 100),
                    "top1_share_of_positive_net": float(max((r["net"] / r["equity"] for r in pos), default=0)
                                                        / max(sum(max(r["net"], 0) / r["equity"] for r in pos), 1e-12)),
                    "by_stream": {s: {"n": len(v), "net_sum_pct_eq": float(sum(r["net"] / r["equity"] for r in v) * 100)}
                                  for s, v in _group(pos, "stream").items()},
                    "walk_forward": walk_forward(log)}
        for r in log:
            allrows.append({"cond": key, **{k: (str(v) if k in ("date", "mature") else v) for k, v in r.items()}})
        print(key, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in res[key].items()
                               if k not in ("by_stream", "walk_forward")}),
              "\n   WF", json.dumps({k: v for k, v in res[key]["walk_forward"].items() if k != "quarters"}),
              "\n   by_stream", json.dumps({s: {k: round(x, 3) for k, x in d.items()} for s, d in res[key]["by_stream"].items()}))
    write_csv(OUT / "hold_value_rows.csv", allrows)
    (OUT / "hold_value_summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _group(rows, k):
    g = defaultdict(list)
    for r in rows:
        g[r[k]].append(r)
    return g


def _spearman(a, b):
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return np.corrcoef(ra, rb)[0, 1]


def pl_frame(dates, v):
    import polars as pl
    return pl.DataFrame({"date": dates, "equity": v, "util": np.zeros(len(v))})


def _episodes(dates, v, top):
    peak = np.maximum.accumulate(v)
    dd = v / peak - 1
    eps, i = [], 0
    while i < len(v):
        if dd[i] < 0:
            j = i
            while j < len(v) and dd[j] < 0:
                j += 1
            t = i + int(dd[i:j].argmin())
            eps.append((dates[max(i - 1, 0)], dates[t], float(dd[t])))
            i = j
        else:
            i += 1
    return [(p, t) for p, t, _ in sorted(eps, key=lambda e: e[2])[:top]]


def main():
    cx = Ctx(need_prot=True)
    OUT.mkdir(parents=True, exist_ok=True)
    fr = frontier(cx)
    write_csv(OUT / "frontier_rows.csv", fr)
    base = {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in csv.DictReader((OUT / "baseline_fullcal.csv").open(encoding="utf-8"))}
    for r in fr:                                           # s = 1 必须精确等于基线
        if abs(r["scale"] - 1.0) < 1e-9 and r["cap_scale"] == 1.0:
            b = base[(r["tier"], r["basis"], str(r["slip"]), str(r["capital"]))]
            assert abs(r["cagr"] - float(b["cagr"])) < 1e-12 and abs(r["dd"] - float(b["dd"])) < 1e-12, r
    fronts = {"F1_riskfrac": defaultdict(list), "F2_riskfrac_x_caps": defaultdict(list)}
    for r in fr:
        k = (r["tier"], r["basis"], r["slip"], r["capital"])
        fronts["F2_riskfrac_x_caps"][k].append((r["scale"], r["cagr"], r["dd"]))
        if r["cap_scale"] == 1.0:
            fronts["F1_riskfrac"][k].append((r["scale"], r["cagr"], r["dd"]))
    res, rows = {}, []
    for (fname, front), (name, cs) in ((f, c) for f in fronts.items() for c in candidates().items()):
        name = f"{name}|{fname}"
        per = defaultdict(list)
        for c in cs:
            k = (c["tier"], c["basis"], c["slip"], c["capital"])
            x = compare_to_frontier(c, front[k])
            rows.append({"cand": name, **{kk: c[kk] for kk in ("tier", "basis", "slip", "capital", "cagr", "dd")}, **x})
            per[c["tier"]].append(x)
        res[name] = {}
        for tier, xs in per.items():
            g1 = [x["gap_cagr_pp"] for x in xs if x["gap_cagr_pp"] is not None]
            g2 = [x["gap_dd_pp"] for x in xs if x["gap_dd_pp"] is not None]
            res[name][tier] = {"n": len(xs), "dominated": sum(x["dominated"] for x in xs),
                               "median_gap_cagr_pp_same_dd": st.median(g1) if g1 else None, "matched_dd": len(g1),
                               "median_gap_dd_pp_same_cagr": st.median(g2) if g2 else None, "matched_cagr": len(g2),
                               "beats_front_same_dd": sum(g > 0 for g in g1), "beats_front_same_cagr": sum(g < 0 for g in g2)}
        print(name, json.dumps({t: {k: (round(v, 3) if isinstance(v, float) else v) for k, v in d.items()} for t, d in res[name].items()}))
    write_csv(OUT / "frontier_compare.csv", rows)
    att = {}
    for tier in B.TIERS:
        att[tier] = attribution(cx, tier)
        att[f"{tier}|P3@0.01"] = attribution(cx, tier, cx.prot[("P3", 0.5)], 0.01)
    (OUT / "frontier_summary.json").write_text(json.dumps({"scales": SCALES, "compare": res, "attribution": att},
                                                          ensure_ascii=False, indent=2),
                                               encoding="utf-8")


if __name__ == "__main__":
    main()
