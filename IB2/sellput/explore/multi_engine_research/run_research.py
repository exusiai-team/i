"""多收益源研究入口（计划 §11）。只读本地数据与 opt/ 的交易缓存；产物写 out/。

PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -B IB2/sellput/explore/multi_engine_research/run_research.py --stage baseline
阶段：baseline（E0 基线重现 + C0 表二）| standalone（E2 独立模块 + 选择）| combined（E3 联合账户）| robustness（E4 诊断）
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import date

import numpy as np

import common as C
import ledger as L
import me_signals as SG

C.block_network()
TICKERS = ("SPY", "QQQ", "TLT", "GLD", "XLE", "IWM")
COND_ORDER = ("tier", "basis", "slip", "capital")


def ctx():
    """b7 的离线上下文：B4/B4X 交易（按 tier/basis/slip 缓存）、831 日历、IWM/SPY 收盘、流→标的。"""
    sys.path[:0] = [str(C.OPT / "b7_research")]
    import run_audit
    return run_audit.Ctx(need_prot=False)


def irx_rates() -> dict:
    """C0 表二：{日期: max(IRX/100 − 0.5%, 0)}（IB 式假设，未核实）。"""
    d = C.daily("^IRX")
    return {t: max(v / 100.0 - 0.005, 0.0) for t, v in zip(d["date"].to_list(), d["close"].to_numpy())}


def b4spec(cx, tier, basis, slip, alpha=0.0):
    S = cx.S
    return L.B4Spec(cx.trades(tier, basis, slip), S.tail_scen(tier), S.TAIL_CAP[tier], cx.spot, cx.sym, alpha)


def metrics(res, cap):
    m = C.stats(res.dates, res.equity)
    m["peak_util"] = float(np.nanmax([r["util"] for r in res.rows]))
    m["rejects"] = len(res.rejects)
    m["fills"] = len(res.fills)
    return m


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- E0

def stage_baseline():
    cx = ctx()
    P = SG.Panel(TICKERS, date(2022, 1, 1), C.CAL_END)
    cal = cx.cal
    assert len(cal) == 831 and cal[0] == C.CAL_START and cal[-1] == C.CAL_END
    ref = {(r["tier"], r["basis"], float(r["slip"]), int(r["capital"])): r
           for r in csv.DictReader((C.OPT / "b7_research/out/reaudit_20260929/baseline_fullcal.csv").open(encoding="utf-8"))}
    rates = irx_rates()
    rows, eqrows, max_err = [], [], 0.0
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        spec = b4spec(cx, tier, basis, slip)
        res = L.run(P, cal, cap, (), L.COSTS_FOR_SLIP[slip], spec)
        L.reconcile(res)
        ref_sim = cx.run(*cond)                                   # accounting.simulate exec
        diff = float(np.abs(res.equity - ref_sim["eq"]["equity"].to_numpy()).max())
        assert diff == 0.0, (cond, diff)
        m = metrics(res, cap)
        want = ref[cond]
        for k, kk in (("cagr", "cagr"), ("maxdd", "dd")):
            e = abs(m[k] - float(want[kk]))
            max_err = max(max_err, e)
            assert e < 1e-12, (cond, k, m[k], want[kk])
        resi = L.run(P, cal, cap, (), L.COSTS_FOR_SLIP[slip], b4spec(cx, tier, basis, slip), interest=rates)
        L.reconcile(resi)
        mi = metrics(resi, cap)
        rows.append({"tier": tier, "basis": basis, "slip": slip, "capital": cap, "cagr": m["cagr"], "dd": m["maxdd"],
                     "sharpe": m["sharpe"], "calmar": m["calmar"], "worst_d": m["worst_d"], "worst_5d": m["worst_5d"],
                     "es975_d": m["es975_d"], "peak_util": m["peak_util"], "trades": len(res.b4_done), "cuts": res.cut,
                     "cagr_int": mi["cagr"], "dd_int": mi["maxdd"], "interest_total": float(sum(r["interest"] for r in resi.rows))})
        for d, e in zip(res.dates, res.equity):
            eqrows.append({"tier": tier, "basis": basis, "slip": slip, "capital": cap, "date": str(d), "equity": e})
        print(cond, f"CAGR {m['cagr']*100:.2f} DD {m['maxdd']*100:.2f} | with interest {mi['cagr']*100:.2f} / {mi['maxdd']*100:.2f}")
    write_csv(C.OUT / "baseline_metrics.csv", rows)
    write_csv(C.OUT / "baseline_equity.csv", eqrows)
    hashes = cx.check_hashes()
    reg = {"registry_sha256": C.sha256(C.REGISTRY), "baseline_max_abs_err_vs_b7_fullcal": max_err,
           "bitwise_equal_accounting_simulate": True, "conditions": len(rows), "calendar": [str(cal[0]), str(cal[-1]), len(cal)],
           "protected_hashes_unchanged": hashes, "inputs": sorted(cx.off.inputs)[:5] + ["..."]}
    C.write_json(C.OUT / "baseline_summary.json", reg)
    print("E0 MATCH", len(rows), "conditions; max err", max_err)


# ---------------------------------------------------------------- E2

LONG_END = date(2026, 9, 25)
CANDS = {"M1_126": ("M1", 126), "M1_63": ("M1", 63), "M1_252": ("M1", 252), "M3_15": ("M3", 1.5), "M3_20": ("M3", 2.0)}
MAIN = {"M1": "M1_126", "M3": "M3_15"}
COSTS = {"base": L.BASE, "stress": L.STRESS}


def long_panel():
    return SG.Panel(TICKERS, date(1999, 1, 1), LONG_END)


def starts(P):
    gld = C.daily("GLD")["date"].to_list()
    iwm = C.daily("IWM")["date"].to_list()
    return {"M1": gld[252], "M3": iwm[201]}


def make(P, cid):
    kind, x = CANDS[cid]
    return L.M1(P, x, name=cid) if kind == "M1" else L.M3(P, x, name=cid)


def exposure_stats(res, P, cap):
    """平均敞口、年换手、成本、对 SPY 的 beta/相关（日收益，复权）。"""
    eq = res.equity
    expo = np.array([r["etf_mv"] / r["equity"] for r in res.rows])
    r = eq[1:] / eq[:-1] - 1
    spy = P.adj[:, P.tickers.index("SPY")]
    idx = [P.ix[d] for d in res.dates]
    rs = spy[idx][1:] / spy[idx][:-1] - 1
    beta = float(np.cov(r, rs)[0, 1] / rs.var()) if rs.var() > 0 else float("nan")
    yrs = (res.dates[-1] - res.dates[0]).days / 365.25
    notional = sum(abs(n) * px for _, _, _, n, px, _ in res.fills)
    return {"avg_exposure": float(expo.mean()), "max_exposure": float(expo.max()), "beta_spy": beta,
            "corr_spy": float(np.corrcoef(r, rs)[0, 1]), "turnover_per_year": float(notional / eq.mean() / yrs),
            "comm_total_pct": float(sum(x["comm"] for x in res.rows) / cap * 100),
            "slip_total_pct": float(sum(x["slip"] for x in res.rows) / cap * 100),
            "div_total_pct": float(sum(x["div"] for x in res.rows) / cap * 100)}


def by_year(res):
    out = {}
    d, v = res.dates, res.equity
    ys = sorted({x.year for x in d})
    for y in ys:
        k = [i for i, x in enumerate(d) if x.year == y]
        a = v[max(k[0] - 1, 0):k[-1] + 1]
        out[y] = {"ret": float(a[-1] / a[0] - 1), "dd": float((a / np.maximum.accumulate(a) - 1).min())}
    return out


def folds(res, first_val_year):
    d, v = res.dates, res.equity
    r = v[1:] / v[:-1] - 1
    yrs = np.array([x.year for x in d[1:]])
    out = {}
    for y in range(first_val_year, 2027):
        m = yrs == y
        if m.sum() > 20:
            out[y] = C.sharpe(r[m])
    return out


def stage_standalone():
    reg = C.registry()
    P = long_panel()
    st = starts(P)
    win = [d for d in P.dates if C.CAL_START <= d <= C.CAL_END]
    assert len(win) == 831
    rows, fold_rows, summ = [], [], {"registry_sha256": C.sha256(C.REGISTRY), "starts": {k: str(v) for k, v in st.items()}}
    runs = {}
    for cid, (kind, _) in CANDS.items():
        cal = [d for d in P.dates if d >= st[kind]]
        for cname, cost in COSTS.items():
            for cap in reg["capitals"]:
                for wname, c_ in (("long", cal), ("b4win", win)):
                    res = L.run(P, c_, cap, [(make(P, cid), 1.0)], cost)
                    L.reconcile(res)
                    m = metrics(res, cap)
                    m.update(exposure_stats(res, P, cap))
                    rows.append({"cand": cid, "window": wname, "costs": cname, "capital": cap, **m})
                    runs[(cid, wname, cname, cap)] = res
        print(cid, "done", {k: round(v, 4) for k, v in rows[-1].items() if k in ("cagr", "maxdd", "sharpe")})
    # 对照
    ctrl = {}
    for cname, cost in COSTS.items():
        cal = [d for d in P.dates if d >= st["M1"]]
        res = L.run(P, cal, 100_000, [(L.M1(P, 126, force_on=True), 1.0)], cost)
        L.reconcile(res)
        ctrl[("M1_passive", cname)] = res
        m = metrics(res, 100_000)
        m.update(exposure_stats(res, P, 100_000))
        rows.append({"cand": "M1_passive", "window": "long", "costs": cname, "capital": 100_000, **m})
    for kind in ("M1", "M3"):
        cal = [d for d in P.dates if d >= st[kind]]
        spy = P.adj[[P.ix[d] for d in cal], P.tickers.index("SPY")]
        m = C.stats(cal, spy / spy[0])
        rows.append({"cand": f"SPY_buyhold_{kind}start", "window": "long", "costs": "none", "capital": 0, **m})
    # 随机入场（M3 归因诊断）
    rng = np.random.default_rng(20260930)
    rnd = {}
    for cid in ("M3_15", "M3_20"):
        base = runs[(cid, "long", "stress", 100_000)]
        cal = base.dates
        eligible = sum(1 for d in cal if any(
            not np.isnan(P.adj[P.ix[d] - 200:P.ix[d] + 1, P.tickers.index(t)]).any()
            and P.adj[P.ix[d], P.tickers.index(t)] > P.adj[P.ix[d] - 199:P.ix[d] + 1, P.tickers.index(t)].mean()
            for t in SG.M3_UNIVERSE))
        n_ent = sum(1 for f in base.fills if f[3] > 0)
        p = n_ent / max(eligible, 1)
        sh, cg = [], []
        for s in range(200):
            rr = L.run(P, cal, 100_000, [(L.RandomM3(P, p, np.random.default_rng(rng.integers(1 << 32))), 1.0)], L.STRESS)
            m = C.stats(rr.dates, rr.equity)
            sh.append(m["sharpe"])
            cg.append(m["cagr"])
        mm = C.stats(base.dates, base.equity)
        rnd[cid] = {"p": p, "entries": n_ent, "eligible_days": eligible, "cand_sharpe": mm["sharpe"], "cand_cagr": mm["cagr"],
                    "rand_sharpe_p5_p50_p95": [float(np.percentile(sh, q)) for q in (5, 50, 95)],
                    "rand_cagr_p5_p50_p95": [float(np.percentile(cg, q)) for q in (5, 50, 95)],
                    "cand_sharpe_pctile": float((np.array(sh) < mm["sharpe"]).mean())}
        print("random", cid, rnd[cid])
    summ["random_entry"] = rnd
    # 折
    first_val = {"M1": st["M1"].year + 6, "M3": st["M3"].year + 6}
    scores = {}
    for cid, (kind, _) in CANDS.items():
        f = folds(runs[(cid, "long", "stress", 100_000)], first_val[kind])
        full = {y: s for y, s in f.items() if y <= 2025}
        scores[cid] = float(np.median(list(full.values())))
        for y, s in f.items():
            fold_rows.append({"cand": cid, "year": y, "sharpe_stress_100k": s, "partial": y == 2026})
    f = folds(ctrl[("M1_passive", "stress")], first_val["M1"])
    for y, s in f.items():
        fold_rows.append({"cand": "M1_passive", "year": y, "sharpe_stress_100k": s, "partial": y == 2026})
    # 门槛
    gates = {}
    for cid, (kind, _) in CANDS.items():
        r = next(x for x in rows if (x["cand"], x["window"], x["costs"], x["capital"]) == (cid, "long", "stress", 100_000))
        if kind == "M1":
            ref = next(x for x in rows if (x["cand"], x["costs"]) == ("M1_passive", "stress"))["sharpe"]
        else:
            ref = next(x for x in rows if x["cand"] == "SPY_buyhold_M3start")["sharpe"]
        gates[cid] = {"a_cagr_stress_pos": r["cagr"] > 0, "b_reconciled": True, "c_sharpe_gt_passive": r["sharpe"] > ref,
                      "sharpe": r["sharpe"], "passive_sharpe": ref, "fold_median_sharpe": scores[cid],
                      "turnover": r["turnover_per_year"]}
        gates[cid]["pass"] = all(gates[cid][k] for k in ("a_cagr_stress_pos", "b_reconciled", "c_sharpe_gt_passive"))
    sel = {}
    for kind in ("M1", "M3"):
        ok = [c for c in CANDS if CANDS[c][0] == kind and gates[c]["pass"]]
        if ok:
            sel[kind] = sorted(ok, key=lambda c: (-scores[c], c != MAIN[kind], gates[c]["turnover"], c))[0]
        else:
            sel[kind] = None
    summ.update({"gates": gates, "fold_scores": scores, "selected": sel, "first_validation_year": first_val,
                 "by_year": {cid: by_year(runs[(cid, "long", "stress", 100_000)]) for cid in CANDS},
                 "by_year_passive": by_year(ctrl[("M1_passive", "stress")])})
    # B4 相关（831 窗口，$100k，基础成本 ↔ slip 0.5）
    import polars as pl
    be = pl.read_csv(C.OUT / "baseline_equity.csv").filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5)
                                                           & (pl.col("capital") == 100000))
    corr = {}
    for tier in ("B4", "B4X"):
        bv = be.filter(pl.col("tier") == tier)["equity"].to_numpy()
        rb = bv[1:] / bv[:-1] - 1
        worst = np.argsort(rb)[:10]
        for cid in CANDS:
            mv = runs[(cid, "b4win", "base", 100_000)].equity
            rm = mv[1:] / mv[:-1] - 1
            corr[f"{tier}|{cid}"] = {"corr": float(np.corrcoef(rb, rm)[0, 1]),
                                     "mod_ret_on_base_worst10_days_pct": [round(float(rm[i]) * 100, 2) for i in worst],
                                     "mod_sum_on_worst10_pct": float(rm[worst].sum() * 100)}
    summ["b4_window_corr"] = corr
    write_csv(C.OUT / "standalone_metrics.csv", rows)
    write_csv(C.OUT / "standalone_folds.csv", fold_rows)
    for cid in CANDS:
        res = runs[(cid, "long", "stress", 100_000)]
        write_csv(C.OUT / f"standalone_daily_{cid}.csv", [{k: (str(v) if k == "date" else v) for k, v in r.items()} for r in res.rows])
        if res.fills:
            write_csv(C.OUT / f"standalone_fills_{cid}.csv",
                      [dict(zip(("date", "module", "ticker", "shares", "price", "commission"), f)) for f in res.fills])
    C.write_json(C.OUT / "standalone_summary.json", summ)
    print(json.dumps({"gates": gates, "scores": scores, "selected": sel}, indent=1, default=str))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=("baseline", "standalone", "combined", "combined_diag", "robustness"))
    a = ap.parse_args()
    t0 = time.time()
    {"baseline": stage_baseline, "standalone": stage_standalone,
     "combined": lambda: __import__("combined").main(),
     "combined_diag": lambda: __import__("combined").main(diag=True)}[a.stage]()
    print(f"done in {time.time() - t0:.0f}s")
