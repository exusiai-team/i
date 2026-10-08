"""第二轮（2026-09-29，不需新数据的两个方向）；预注册，失败即停，不扫相邻阈值。

P5  保护腿计入尾部账本：保护 put 先买，其在各情景的到期内在价值（IWM 冲击）加进 book，短仓可因此多开。
    结构只取已测的 P3 / P4（17–25 天，价外 7% / 10%），预算 0.25% / 0.5% / 1% / 2%；exec 口径。
J3  J1 的 MILP 联合分配 + 账本级浅跌上限（SHALLOW 情景，每天都生效，旧仓 + 新单一起算）。
    上限 = 同条件基线账本在 SHALLOW 情景的历史最坏值（全样本常数，属样本内信息，已披露）。
J3c 对照：FIFO + 同一浅跌上限（不联合分配），用来把“分配价值”和“浅跌上限本身的降风险”分开。
"""
from __future__ import annotations

import csv
import json
import statistics as st

import tail
from allocation import SHALLOW, portfolio_j1
from frontier import compare_to_frontier
from run_audit import OUT, Ctx, gl, verdict, write_csv

P5_GRID = [(v, b) for v in ("P3", "P4") for b in (0.0025, 0.005, 0.01, 0.02)]


def _base():
    return {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): {**r, "cagr": float(r["cagr"]), "dd": float(r["dd"])}
            for r in csv.DictReader((OUT / "baseline_fullcal.csv").open(encoding="utf-8"))}


def _front():
    fr = {}
    for r in csv.DictReader((OUT / "frontier_rows.csv").open(encoding="utf-8")):
        fr.setdefault((r["tier"], r["basis"], float(r["slip"]), int(r["capital"])), []).append(
            (float(r["scale"]), float(r["cagr"]), float(r["dd"])))
    return fr


def _summ(rows, base):
    ver = verdict(rows, base)
    for tier in ver:
        rr = [r for r in rows if r["tier"] == tier]
        ver[tier]["front_dominated"] = sum(r["front_dominated"] for r in rr)
        g = [r["front_gap_cagr_pp"] for r in rr if r["front_gap_cagr_pp"] is not None]
        ver[tier]["median_front_gap_cagr_pp"] = st.median(g) if g else None
    return ver


def p5_main(shallow=False):
    """shallow=True 即 P5s：再加 J3 同款账本级浅跌上限（基线 SHALLOW 历史最坏值），只跑 P3 四档预算。"""
    cx = Ctx(need_prot=True)
    base, front = _base(), _front()
    rows, res = [], {}
    caps2 = {}
    if shallow:
        for c in cx.conditions():
            b = cx.run(*c)
            curve = dict(zip(b["eq"]["date"].to_list(), b["eq"]["equity"].to_list()))
            caps2[c] = tuple(-w for w in tail.book_worst(b["done"], cx.cal, cx.spot, cx.sym, SHALLOW, curve))
    for v, b in (P5_GRID if not shallow else [g for g in P5_GRID if g[0] == "P3"]):
        rr = []
        for c in cx.conditions():
            kw = {"extra_scen": SHALLOW, "extra_caps": caps2[c]} if shallow else {}
            r = cx.run(*c, prot=cx.prot[(v, c[2])], budget=b, prot_in_book=True, **kw)
            m = cx.metrics(r["eq"], c[3])
            fx = compare_to_frontier(m, front[c])
            row = {"cand": f"{v}@{b}", "tier": c[0], "basis": c[1], "slip": c[2], "capital": c[3], **m,
                   "short_trades": len(r["done"]), "short_cut": r["cut"], "puts": len(r["prot_done"]),
                   "prot_total": float(r["ledger"]["prot_pnl"].sum()),
                   "front_dominated": fx["dominated"], "front_gap_cagr_pp": fx["gap_cagr_pp"]}
            rr.append(row)
        rows += rr
        res[f"{v}@{b}"] = _summ(rr, base)
        print(v, b, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items()}
                                for t, d in res[f"{v}@{b}"].items()}, default=int))
    label = "p5s" if shallow else "p5"
    write_csv(OUT / f"{label}_rows.csv", rows)
    (OUT / f"{label}_summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=int), encoding="utf-8")


CHECK = ("P3@0.0025", "P3@0.005", "P4@0.0025")


def _daily_book(done, pdone, cal, spot, sym, scen, curve):
    """每个交易日收盘后，存续短仓（+ 存续保护腿）在情景下的到期内在价值 / 当日权益的最坏值（每个情景一个数）。"""
    import numpy as np
    from tail import shocked, unit_payoff
    by, pby = {}, {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    for tr, u in pdone:
        pby.setdefault(tr.t0, []).append((tr, u))
    live, plive = [], []
    w_all, w_short = np.zeros(len(scen)), np.zeros(len(scen))
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t] + by.get(t, [])
        plive = [(tr, u) for tr, u in plive if tr.dates[-1] > t] + pby.get(t, [])
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        plive = [(tr, u) for tr, u in plive if tr.dates[-1] > t]
        if not live:
            continue
        for j, x in enumerate(shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)):
            s = sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for tr, u in live)
            p = sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x["IWM"]) for tr, u in plive)
            w_short[j] = min(w_short[j], s / curve[t])
            w_all[j] = min(w_all[j], (s + p) / curve[t])
    return w_all, w_short


def p5_check(shallow=False):
    """P5 通过者的核查：逐日全账本尾部（含/不含保护腿）、浅跌、配对块自助对基线、逐段抹掉最坏回撤、REP 段。
    shallow=True：核查 P5s（加账本级浅跌上限），只看 P3@0.0025。"""
    import numpy as np
    from frontier import BLOCK, NBOOT, _calmar, _episodes
    global CHECK
    if shallow:
        CHECK = ("P3@0.0025",)
    cx = Ctx(need_prot=True)
    S = cx.S
    rng = np.random.default_rng(20260930)
    n = len(cx.cal)
    years = (cx.cal[-1] - cx.cal[0]).days / 365.25
    nb = -(-n // BLOCK)
    idx = (rng.integers(0, n - BLOCK + 1, size=(NBOOT, nb))[:, :, None] + np.arange(BLOCK)).reshape(NBOOT, -1)[:, :n]
    rows = []
    for c in cx.conditions():
        tier, basis, slip, cap = c
        b = cx.run(*c)
        bv = b["eq"]["equity"].to_numpy()
        bcurve = dict(zip(cx.cal, bv))
        bm = cx.metrics(b["eq"], cap)
        b_all, _ = _daily_book(b["done"], [], cx.cal, cx.spot, cx.sym, S.tail_scen(tier), bcurve)
        b_sh, _ = _daily_book(b["done"], [], cx.cal, cx.spot, cx.sym, SHALLOW, bcurve)
        eps = _episodes(cx.cal, bv, 3)
        rb = np.diff(np.concatenate([[cap], bv])) / np.concatenate([[cap], bv[:-1]])
        kw = {}
        if shallow:
            kw = {"extra_scen": SHALLOW,
                  "extra_caps": tuple(-w for w in tail.book_worst(b["done"], cx.cal, cx.spot, cx.sym, SHALLOW, bcurve))}
        for name in CHECK:
            v, bud = name.split("@")
            r = cx.run(*c, prot=cx.prot[(v, slip)], budget=float(bud), prot_in_book=True, **kw)
            cv = r["eq"]["equity"].to_numpy()
            curve = dict(zip(cx.cal, cv))
            m = cx.metrics(r["eq"], cap)
            w_all, w_short = _daily_book(r["done"], r["prot_done"], cx.cal, cx.spot, cx.sym, S.tail_scen(tier), curve)
            s_all, _ = _daily_book(r["done"], r["prot_done"], cx.cal, cx.spot, cx.sym, SHALLOW, curve)
            rc = np.diff(np.concatenate([[cap], cv])) / np.concatenate([[cap], cv[:-1]])
            cc, cd, ccal = _calmar(rc[idx], years)
            bc, bd, bcal = _calmar(rb[idx], years)
            row = {"cand": name, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                   "cagr": m["cagr"], "dd": m["dd"], "REP": m["REP"], "REP_dd": m["REP_dd"],
                   "base_cagr": bm["cagr"], "base_dd": bm["dd"], "base_REP": bm["REP"], "base_REP_dd": bm["REP_dd"],
                   "tail_all_min": float(w_all.min()), "tail_short_only_min": float(w_short.min()),
                   "base_tail_min": float(b_all.min()),
                   "shallow_min": float(s_all.min()), "base_shallow_min": float(b_sh.min()),
                   "boot_p_calmar_gt_base": float((ccal > bcal).mean()),
                   "boot_p_dual": float(((cc >= bc) & (cd >= bd)).mean()),
                   "boot_dcal_p05": float(np.percentile(ccal / bcal - 1, 5)),
                   "boot_dcal_p50": float(np.percentile(ccal / bcal - 1, 50)),
                   "boot_dcal_p95": float(np.percentile(ccal / bcal - 1, 95))}
            for j, (pk, tr) in enumerate(eps):
                mask = np.array([pk < d <= tr for d in cx.cal])
                a = _calmar(np.where(mask, 0.0, rc), years)
                z = _calmar(np.where(mask, 0.0, rb), years)
                row[f"drop_ep{j + 1}_dcal"] = float(a[2] / z[2] - 1)
                row[f"drop_ep{j + 1}_dual"] = bool(a[0] >= z[0] and a[1] >= z[1])
            rows.append(row)
        print(c, "done")
    tag = "p5s_check" if shallow else "p5_check"
    write_csv(OUT / f"{tag}_rows.csv", rows)
    out = {}
    for name in CHECK:
        out[name] = {}
        for tier in ("B4", "B4X"):
            rr = [r for r in rows if r["cand"] == name and r["tier"] == tier]
            med = lambda k: st.median(r[k] for r in rr)
            out[name][tier] = {
                "tail_all_min_worst": min(r["tail_all_min"] for r in rr), "tail_short_only_min_worst": min(r["tail_short_only_min"] for r in rr),
                "base_tail_min_worst": min(r["base_tail_min"] for r in rr),
                "shallow_deeper_pp_median": st.median((r["base_shallow_min"] - r["shallow_min"]) * 100 for r in rr),
                "REP_dcagr_pp_median": st.median((r["REP"] - r["base_REP"]) * 100 for r in rr),
                "REP_ddd_pp_median": st.median((-r["REP_dd"] + r["base_REP_dd"]) * 100 for r in rr),
                "boot_p_calmar_gt_base": med("boot_p_calmar_gt_base"), "boot_p_dual": med("boot_p_dual"),
                "boot_dcal_p05_p50_p95": [med("boot_dcal_p05"), med("boot_dcal_p50"), med("boot_dcal_p95")],
                **{f"drop_ep{j}_dual": sum(r[f"drop_ep{j}_dual"] for r in rr) for j in (1, 2, 3)},
                **{f"drop_ep{j}_dcal_median": med(f"drop_ep{j}_dcal") for j in (1, 2, 3)}}
            print(name, tier, json.dumps({k: (round(x, 4) if isinstance(x, float) else x) for k, x in out[name][tier].items()}, default=str))
    (OUT / f"{tag}_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def j3_main():
    import datetime as dt
    cx = Ctx(need_prot=False)
    S = cx.S
    base, front = _base(), _front()
    start = dt.date(cx.cal[0].year + 1, cx.cal[0].month, 1)
    rows = {"J3c": [], "J3": []}
    for c in cx.conditions():
        tier, basis, slip, cap = c
        b = cx.run(*c)
        bcurve = dict(zip(b["eq"]["date"].to_list(), b["eq"]["equity"].to_list()))
        caps2 = tuple(-w for w in tail.book_worst(b["done"], cx.cal, cx.spot, cx.sym, SHALLOW, bcurve))
        rc = cx.run(*c, extra_scen=SHALLOW, extra_caps=caps2)
        eq, done, cut, stats = portfolio_j1(cx.trades(*c[:3]), cx.cal, gl.RISK_FRAC, cap, cx.spot, cx.sym, S.tail_scen(tier),
                                            S.TAIL_CAP[tier], mode="run", start=start, extra_scen=SHALLOW, extra_caps=caps2)
        for name, e, d in (("J3c", rc["eq"], rc["done"]), ("J3", eq, done)):
            m = cx.metrics(e, cap)
            curve = dict(zip(e["date"].to_list(), e["equity"].to_list()))
            sh = tail.book_worst(d, cx.cal, cx.spot, cx.sym, SHALLOW, curve)
            fx = compare_to_frontier(m, front[c])
            rows[name].append({"tier": tier, "basis": basis, "slip": slip, "capital": cap, **m, "trades": len(d),
                               "shallow_caps": json.dumps([round(x, 5) for x in caps2]),
                               "shallow_worst": json.dumps([round(x, 5) for x in sh]),
                               "shallow_over_cap_pp": max((-w - k) * 100 for w, k in zip(sh, caps2)),
                               "front_dominated": fx["dominated"], "front_gap_cagr_pp": fx["gap_cagr_pp"],
                               **({"changed_days": stats["changed_days"], "fallback_days": stats["fallback_days"],
                                   "solver_fail": stats["solver_fail"]} if name == "J3" else {})})
        print(c, {n: (round(v[-1]["cagr"], 4), round(v[-1]["dd"], 4)) for n, v in rows.items()},
              "base", (round(base[c]["cagr"], 4), round(base[c]["dd"], 4)), "changed", stats["changed_days"])
    res = {}
    for name, rr in rows.items():
        write_csv(OUT / f"{name.lower()}_rows.csv", rr)
        res[name] = {"vs_base": _summ(rr, base)}
    ctrl = {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in rows["J3c"]}
    res["J3"]["vs_J3c"] = verdict(rows["J3"], ctrl)
    (OUT / "j3_summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=int), encoding="utf-8")
    print(json.dumps(res, indent=1, default=int))
