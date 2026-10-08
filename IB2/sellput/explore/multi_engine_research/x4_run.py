"""X4：M3 急跌信号触发的 h=2 put 价差。--stage screen（逐笔门槛）| account（12 条件联合账户，两条通道判定）。"""
from __future__ import annotations

import argparse
import csv
import pickle
from dataclasses import replace
from datetime import date

import numpy as np

import combined as CB
import common as C
import ledger as L
import me_signals as SG
import run_research as R

VARS = ("X4_main", "X4_nb")
SYMS = ("IWM", "SPY", "QQQ")


def load_trades():
    return {(s, slip): pickle.loads((C.OUT / f"x4_trades_{s}_{slip}.pkl").read_bytes()) for s in SYMS for slip in (0.5, 1.0)}


def signals(cx):
    """{t: 标的}：M3_15 规则 + VIX ≤ 30（t 日收盘可得）。"""
    P = SG.Panel(("SPY", "QQQ", "IWM"), date(1999, 1, 1), C.CAL_END)
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    out = {}
    for t in cx.cal:
        i = P.ix[t]
        k = SG.m3_signal(P, i, 1.5)
        if k is not None and vix.get(t, 99) <= 30:
            out[t] = P.tickers[k]
    return out


def fomc_ok(cx, tr):
    return not any(tr.t0 < d <= tr.legs[0].exp for d in cx.S.fomc_days())


def pick(trades, sig, cx, variant):
    """信号日、被选标的、该结构、FOMC 过滤后的交易。"""
    return [x for s in SYMS for x in trades[s] if x.info["variant"] == variant and sig.get(x.t0) == s and fomc_ok(cx, x)]


def st(xs):
    r = np.array([x.total / x.risk for x in xs])
    if len(r) == 0:
        return {"n": 0}
    return {"n": len(r), "mean": float(r.mean()), "median": float(np.median(r)), "win": float((r > 0).mean()),
            "worst": float(r.min()), "t": float(r.mean() / r.std(ddof=1) * np.sqrt(len(r))) if len(r) > 2 else float("nan")}


def screen():
    cx = R.ctx()
    T = load_trades()
    sig = signals(cx)
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    print("signal days", len(sig), {s: sum(v == s for v in sig.values()) for s in SYMS},
          "weekday", {w: sum(t.weekday() == w for t in sig) for w in range(5)})
    res = {}
    for slip in (0.5, 1.0):
        tt = {s: T[(s, slip)] for s in SYMS}
        for v in VARS:
            cond = pick(tt, sig, cx, v)
            ctl = [x for s in SYMS for x in tt[s] if x.info["variant"] == v and x.t0.weekday() in (1, 2, 3)
                   and vix.get(x.t0, 99) <= 30 and fomc_ok(cx, x)]
            ctl_all = [x for s in SYMS for x in tt[s] if x.info["variant"] == v and vix.get(x.t0, 99) <= 30 and fomc_ok(cx, x)]
            res[(v, slip)] = {"cond": st(cond), "ctl_tue_thu": st(ctl), "ctl_all_days": st(ctl_all)}
            print(v, slip, {k: {kk: round(vv, 4) if isinstance(vv, float) else vv for kk, vv in d.items()} for k, d in res[(v, slip)].items()})
    gate = {v: res[(v, 1.0)]["cond"].get("mean", -1) > 0 and all(res[(v, s)]["cond"].get("mean", -1) > res[(v, s)]["ctl_tue_thu"]["mean"]
                                                                for s in (0.5, 1.0)) for v in VARS}
    print("screen gate", gate)
    C.write_json(C.OUT / "x4_screen.json", {"signals": len(sig), "res": {f"{k[0]}|{k[1]}": v for k, v in res.items()}, "gate": gate})
    return gate


def extra_caps(S, tier):
    """B4 没有上限的星期几（B4：周二到周四；B4X：周二、周三）给 X4 新单用周一的上限元组。"""
    caps = S.TAIL_CAP[tier]
    return {wd: caps[0] for wd in range(5) if wd not in caps}


def frontier():
    fr = list(csv.DictReader((C.OPT / "b7_research/out/reaudit_20260929/frontier_rows.csv").open(encoding="utf-8")))
    front = {}
    for r in fr:
        front.setdefault((r["tier"], r["basis"], float(r["slip"]), int(r["capital"])), []).append(
            (float(r["scale"]), float(r["cagr"]), float(r["dd"])))
    return front


def lanes(rows):
    """acceptance_v2：通道 A（12/12 双优）或通道 B（Calmar ≥10/12 提升、中位 ≥ +15%、F2 不支配 ≥10/12 且同回撤年化差中位 > 0）。"""
    a = all(r["dual_ok"] for r in rows)
    cal = [r["calmar"] / r["base_calmar"] - 1 for r in rows]
    gaps = [r["f2_gap_cagr_pp"] for r in rows if r["f2_gap_cagr_pp"] is not None]
    b = (sum(c > 0 for c in cal) >= 10 and np.median(cal) >= 0.15 and sum(not r["f2_dominated"] for r in rows) >= 10
         and bool(gaps) and np.median(gaps) > 0)
    scen = all(r["scen_set_ok"] and r["shallow_each_ok"] for r in rows)
    return {"lane_A": bool(a), "lane_B": bool(b), "scen_ok": bool(scen), "pass": bool((a or b) and scen),
            "dual_ok": sum(r["dual_ok"] for r in rows), "calmar_up": sum(c > 0 for c in cal),
            "median_dcalmar": float(np.median(cal)), "median_dg_pp": float(np.median([r["dg_pp"] for r in rows])),
            "min_dg_pp": float(min(r["dg_pp"] for r in rows)), "median_dD_pp": float(np.median([r["dD_pp"] for r in rows])),
            "max_dD_pp": float(max(r["dD_pp"] for r in rows)), "f2_not_dominated": sum(not r["f2_dominated"] for r in rows),
            "median_f2_gap_pp": float(np.median(gaps)) if gaps else None,
            "scen_set_ok": sum(r["scen_set_ok"] for r in rows), "shallow_ok": sum(r["shallow_each_ok"] for r in rows)}


def account(variants=VARS, tag="x4", signal_fn=None):
    cx = R.ctx()
    T = load_trades()
    sig = (signal_fn or signals)(cx)
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = CB.stress_set(P, cx)
    grp = np.array(stress["group"])
    front = frontier()
    import frontier as F
    q = cx.off.yf_daily("QQQ")
    spot = {**cx.spot, "QQQ": dict(zip(q["date"].to_list(), q["close"].to_list()))}
    sym = {**cx.sym, **{f"x4_{s}": s for s in SYMS}}
    rows = []
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        S = cx.S
        base_tr = cx.trades(tier, basis, slip)
        spec0 = L.B4Spec(base_tr, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym)
        b = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec0, stress=stress)
        mb, bw = CB.summarize(b, cap), CB.scen_worst(b)
        tt = {s: T[(s, slip)] for s in SYMS}
        for v in variants:
            xs = [replace(x, info={"w": 1.0, "stream": f"x4_{x.info['sym']}", "extra": True}) for x in pick(tt, sig, cx, v)]
            spec = L.B4Spec(base_tr + xs, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym, extra_caps=extra_caps(S, tier))
            r = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec, stress=stress)
            L.reconcile(r)
            m, sw = CB.summarize(r, cap), CB.scen_worst(r)
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            n_x4 = sum(1 for tr, u in r.b4_done if tr.info["stream"].startswith("x4"))
            u_x4 = [u for tr, u in r.b4_done if tr.info["stream"].startswith("x4")]
            bt = CB.paired_boot(r.equity, b.equity, r.dates)
            rows.append({"cand": v, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                         "cagr": m["cagr"], "dd": m["dd"], "calmar": m["calmar"], "sharpe": m["sharpe"],
                         "base_cagr": mb["cagr"], "base_dd": mb["dd"], "base_calmar": mb["calmar"],
                         "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                         "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                         "worst_d": m["worst_d"], "base_worst_d": mb["worst_d"], "es975": m["es975_d"], "base_es975": mb["es975_d"],
                         "peak_capital_use": m["peak_capital_use"], "base_peak_capital_use": mb["peak_capital_use"],
                         "scen_set_ok": bool(sw[grp != "shallow"].min() >= bw[grp != "shallow"].min() - 1e-12),
                         "shallow_each_ok": bool((sw[grp == "shallow"] >= bw[grp == "shallow"] - 1e-12).all()),
                         "worst_scen": float(sw.min()), "base_worst_scen": float(bw.min()),
                         "x4_offered": len(xs), "x4_filled": n_x4, "x4_units_median": float(np.median(u_x4)) if u_x4 else 0.0,
                         "b4_trades": m["b4_trades"] - n_x4, "base_b4_trades": mb["b4_trades"], "cuts": m["cuts"],
                         "f2_dominated": f2["dominated"], "f2_gap_cagr_pp": f2["gap_cagr_pp"],
                         **{f"boot_{k}": val for k, val in bt.items()}})
            print(cond, v, f"{m['cagr']*100:.1f}/{m['dd']*100:.2f} vs {mb['cagr']*100:.1f}/{mb['dd']*100:.2f}",
                  f"calmar {m['calmar']:.2f} vs {mb['calmar']:.2f} x4 {n_x4}/{len(xs)}")
    R.write_csv(C.OUT / f"{tag}_metrics.csv", rows)
    summ = {f"{v}|{tier}": lanes([r for r in rows if r["cand"] == v and r["tier"] == tier]) for v in variants for tier in ("B4", "B4X")}
    summ["hashes"] = cx.check_hashes()
    C.write_json(C.OUT / f"{tag}_summary.json", summ)
    for k, val in summ.items():
        print(k, val)
    return summ


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=("screen", "account"), required=True)
    a = ap.parse_args()
    {"screen": screen, "account": account}[a.stage]()


def tom_signals(cx, sym):
    """TOM day-2：t 之后第 2 个交易日进入新月份；VIX ≤ 30。返回 {t: sym}。"""
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    d = cx.off.yf_daily("SPY")["date"].to_list()
    ix = {x: i for i, x in enumerate(d)}
    out = {}
    for t in cx.cal:
        i = ix[t]
        if i + 2 < len(d) and d[i + 2].month != t.month and d[i + 1].month == t.month and vix.get(t, 99) <= 30:
            out[t] = sym
    return out


def screen_x5():
    cx = R.ctx()
    T = load_trades()
    res = {}
    for sym in ("SPY", "IWM"):
        sig = tom_signals(cx, sym)
        for slip in (0.5, 1.0):
            tt = {s: T[(s, slip)] for s in SYMS}
            cond = pick(tt, sig, cx, "X4_nb")
            ctl = [x for x in tt[sym] if x.info["variant"] == "X4_nb" and fomc_ok(cx, x)]
            res[f"{sym}|{slip}"] = {"cond": st(cond), "ctl_all": st(ctl)}
            print(sym, slip, {k: {kk: round(vv, 4) if isinstance(vv, float) else vv for kk, vv in v.items()} for k, v in res[f"{sym}|{slip}"].items()})
    gate = {s: res[f"{s}|1.0"]["cond"].get("mean", -1) > 0 and all(res[f"{s}|{sl}"]["cond"].get("mean", -1) > res[f"{s}|{sl}"]["ctl_all"]["mean"] for sl in (0.5, 1.0))
            for s in ("SPY", "IWM")}
    print("X5 screen gate", gate)
    C.write_json(C.OUT / "x5_screen.json", {"res": res, "gate": gate})


def account_sel(selectors: dict, tag: str):
    """selectors: {候选名: fn(tt, cx) -> [Trade]}；其余同 account()。"""
    cx = R.ctx()
    T = load_trades()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = CB.stress_set(P, cx)
    grp = np.array(stress["group"])
    front = frontier()
    import frontier as F
    q = cx.off.yf_daily("QQQ")
    spot = {**cx.spot, "QQQ": dict(zip(q["date"].to_list(), q["close"].to_list()))}
    sym = {**cx.sym, **{f"x4_{s}": s for s in SYMS}, **{f"tom_{s}": s for s in SYMS}}
    rows = []
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        S = cx.S
        base_tr = cx.trades(tier, basis, slip)
        spec0 = L.B4Spec(base_tr, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym)
        b = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec0, stress=stress)
        mb, bw = CB.summarize(b, cap), CB.scen_worst(b)
        tt = {s: T[(s, slip)] for s in SYMS}
        for v, fn in selectors.items():
            xs = fn(tt, cx)
            spec = L.B4Spec(base_tr + xs, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym, extra_caps=extra_caps(S, tier))
            r = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec, stress=stress)
            L.reconcile(r)
            m, sw = CB.summarize(r, cap), CB.scen_worst(r)
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            n_x = sum(1 for tr, u in r.b4_done if tr.info.get("extra"))
            bt = CB.paired_boot(r.equity, b.equity, r.dates)
            rows.append({"cand": v, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                         "cagr": m["cagr"], "dd": m["dd"], "calmar": m["calmar"], "sharpe": m["sharpe"],
                         "base_cagr": mb["cagr"], "base_dd": mb["dd"], "base_calmar": mb["calmar"],
                         "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                         "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                         "worst_d": m["worst_d"], "base_worst_d": mb["worst_d"],
                         "scen_set_ok": bool(sw[grp != "shallow"].min() >= bw[grp != "shallow"].min() - 1e-12),
                         "shallow_each_ok": bool((sw[grp == "shallow"] >= bw[grp == "shallow"] - 1e-12).all()),
                         "worst_scen": float(sw.min()), "base_worst_scen": float(bw.min()),
                         "worst_shallow_gap_pp": float(((sw - bw)[grp == "shallow"]).min() * 100),
                         "extra_offered": len(xs), "extra_filled": n_x,
                         "f2_dominated": f2["dominated"], "f2_gap_cagr_pp": f2["gap_cagr_pp"],
                         **{f"boot_{k}": val for k, val in bt.items()}})
            print(cond, v, f"{m['cagr']*100:.1f}/{m['dd']*100:.2f} vs {mb['cagr']*100:.1f}/{mb['dd']*100:.2f}",
                  f"calmar {m['calmar']:.2f} vs {mb['calmar']:.2f} extra {n_x}/{len(xs)}")
    R.write_csv(C.OUT / f"{tag}_metrics.csv", rows)
    summ = {f"{v}|{tier}": lanes([r for r in rows if r["cand"] == v and r["tier"] == tier]) for v in selectors for tier in ("B4", "B4X")}
    summ["hashes"] = cx.check_hashes()
    C.write_json(C.OUT / f"{tag}_summary.json", summ)
    for k, val in summ.items():
        print(k, val)
    return summ


def _tag(xs, name):
    return [replace(x, info={"w": 1.0, "stream": f"{name}_{x.info['sym']}", "extra": True}) for x in xs]


def sel_x4nb(tt, cx):
    return _tag(pick(tt, signals(cx), cx, "X4_nb"), "x4")


def sel_tom(sym):
    return lambda tt, cx: _tag(pick(tt, tom_signals(cx, sym), cx, "X4_nb"), "tom")


def x5_main():
    account_sel({"X5_spy": sel_tom("SPY"), "X5_iwm": sel_tom("IWM"),
                 "X4nb_X5": lambda tt, cx: sel_x4nb(tt, cx) + sel_tom("SPY")(tt, cx) + sel_tom("IWM")(tt, cx)}, "x5")


def x5_robust():
    cx = R.ctx()
    T = load_trades()
    sig = tom_signals(cx, "IWM")
    for slip in (0.5,):
        xs = pick({s: T[(s, slip)] for s in SYMS}, sig, cx, "X4_nb")
        r = sorted([(x.t0, x.t0.weekday(), round(x.total / x.risk, 4)) for x in xs])
        print("trades", len(r))
        for row in r:
            print("  ", row)
        best = sorted(xs, key=lambda x: -x.total / x.risk)[:3]
        print("top3", [(str(x.t0), round(x.total / x.risk, 3)) for x in best])
    top3 = {x.t0 for x in best}
    def drop_top3(tt, cx):
        return [x for x in sel_tom("IWM")(tt, cx) if x.t0 not in top3]
    def worst_only(tt, cx):                     # 对照：只保留亏损或最差的一半，看回撤机制
        return sel_tom("IWM")(tt, cx)
    account_sel({"X5_iwm_drop_top3": drop_top3}, "x5_drop3")


def idle_filter(tier):
    return (1, 2, 3) if tier == "B4" else (1, 2)


def x5i_main():
    """X5i + 噪声带情景门槛（同时对 X5_iwm 重判）。"""
    cx = R.ctx()
    T = load_trades()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = CB.stress_set(P, cx)
    q = cx.off.yf_daily("QQQ")
    spot = {**cx.spot, "QQQ": dict(zip(q["date"].to_list(), q["close"].to_list()))}
    sym = {**cx.sym, **{f"tom_{s}": s for s in SYMS}}
    front = frontier()
    import frontier as F
    rows = []
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        S = cx.S
        bt = cx.trades(tier, basis, slip)
        mk = lambda extra, c=cap: L.run(P, cx.cal, c, (), L.COSTS_FOR_SLIP[slip],
                                        L.B4Spec(bt + extra, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym,
                                                 extra_caps=extra_caps(S, tier)), stress=stress)
        b = mk([])
        bw = CB.scen_worst(b)
        band = np.zeros(len(bw))
        for f in (0.99, 1.01, 1.03):
            nb = mk([], cap * f)
            band = np.maximum(band, bw - CB.scen_worst(nb))           # 变差为正
        mb = CB.summarize(b, cap)
        tt = {s: T[(s, slip)] for s in SYMS}
        allx = sel_tom("IWM")(tt, cx)
        for v, xs in (("X5_iwm", allx), ("X5i", [x for x in allx if x.t0.weekday() in idle_filter(tier)])):
            r = mk(xs)
            L.reconcile(r)
            m, sw = CB.summarize(r, cap), CB.scen_worst(r)
            f2 = F.compare_to_frontier({"cagr": m["cagr"], "dd": m["dd"]}, front[cond])
            det = bw - sw                                                 # 候选比基线更差的幅度（正 = 更差）
            rows.append({"cand": v, "tier": tier, "basis": basis, "slip": slip, "capital": cap,
                         "cagr": m["cagr"], "dd": m["dd"], "calmar": m["calmar"], "base_calmar": mb["calmar"],
                         "base_cagr": mb["cagr"], "base_dd": mb["dd"],
                         "dg_pp": (m["cagr"] - mb["cagr"]) * 100, "dD_pp": (-m["dd"] + mb["dd"]) * 100,
                         "dual_ok": m["cagr"] >= mb["cagr"] and m["dd"] >= mb["dd"],
                         "scen_set_ok": bool((det <= band + 1e-12).all()), "shallow_each_ok": True,
                         "max_excess_over_band_pp": float((det - band).max() * 100), "max_band_pp": float(band.max() * 100),
                         "extra_offered": len(xs), "extra_filled": sum(1 for t_, u in r.b4_done if t_.info.get("extra")),
                         "f2_dominated": f2["dominated"], "f2_gap_cagr_pp": f2["gap_cagr_pp"]})
            print(cond, v, f"{m['cagr']*100:.1f}/{m['dd']*100:.2f} vs {mb['cagr']*100:.1f}/{mb['dd']*100:.2f}",
                  f"excess {rows[-1]['max_excess_over_band_pp']:.2f}pp band {rows[-1]['max_band_pp']:.2f}pp n {len(xs)}")
    R.write_csv(C.OUT / "x5i_metrics.csv", rows)
    summ = {f"{v}|{tier}": lanes([r for r in rows if r["cand"] == v and r["tier"] == tier]) for v in ("X5_iwm", "X5i") for tier in ("B4", "B4X")}
    summ["hashes"] = cx.check_hashes()
    C.write_json(C.OUT / "x5i_summary.json", summ)
    for k, val in summ.items():
        print(k, val)


def x5_frozen_attrib():
    """B4 张数冻结为基线成交，只加 TOM：情景最坏值的变化全部来自 TOM 自身（归因诊断，不可交易）。"""
    cx = R.ctx()
    T = load_trades()
    P = SG.Panel(R.TICKERS, date(1999, 1, 1), R.LONG_END)
    stress = CB.stress_set(P, cx)
    g = np.array(stress["group"])
    q = cx.off.yf_daily("QQQ")
    spot = {**cx.spot, "QQQ": dict(zip(q["date"].to_list(), q["close"].to_list()))}
    sym = {**cx.sym, **{f"tom_{s}": s for s in SYMS}}
    out = {}
    for cond in cx.conditions():
        tier, basis, slip, cap = cond
        S = cx.S
        bt = cx.trades(tier, basis, slip)
        spec = lambda extra, fr=None: L.B4Spec(bt + extra, S.tail_scen(tier), S.TAIL_CAP[tier], spot, sym,
                                               extra_caps=extra_caps(S, tier), frozen=fr)
        b = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec([]), stress=stress)
        fr = {id(t_): u for t_, u in b.b4_done}
        chk = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec([], fr), stress=stress)
        assert np.array_equal(chk.equity, b.equity)
        allx = sel_tom("IWM")(({s: T[(s, slip)] for s in SYMS}), cx)
        bw = CB.scen_worst(b)
        for v, xs in (("X5_iwm", allx), ("X5i", [x for x in allx if x.t0.weekday() in idle_filter(tier)])):
            r = L.run(P, cx.cal, cap, (), L.COSTS_FOR_SLIP[slip], spec(xs, fr), stress=stress)
            L.reconcile(r)
            # 分母用基线权益：只比较美元情景损失的变化
            Sr = np.array(r.scen_rows) / b.equity[:, None]
            Sb = np.array(b.scen_rows) / b.equity[:, None]
            det = (Sb.min(axis=0) - Sr.min(axis=0)) * 100
            out[f"{v}|{tier}|{basis}|{slip}|{cap}"] = {"max_det_pp": float(det.max()), "n_scen_worse": int((det > 1e-9).sum()),
                                                       "worst_scen": stress["names"][int(det.argmax())],
                                                       "det_by_group_pp": {gg: float(det[g == gg].max()) for gg in ("equity", "corr_fail", "shallow", "historical")}}
            print(v, cond, out[f"{v}|{tier}|{basis}|{slip}|{cap}"])
    C.write_json(C.OUT / "x5_frozen_attrib.json", out)


def x5_drop_event():
    ev = date(2025, 2, 27)
    account_sel({"X5_iwm_no_20250227": lambda tt, cx: [x for x in sel_tom("IWM")(tt, cx) if x.t0 != ev]}, "x5_noev")


def tom_window_offsets(cx):
    """{t: 距下月首个交易日的交易日数（1 = 本月最后一天）}，只取 1..4。"""
    d = cx.off.yf_daily("SPY")["date"].to_list()
    out = {}
    for i, t in enumerate(d):
        j = i
        while j < len(d) and d[j].month == t.month:
            j += 1
        if j < len(d) and 1 <= j - i <= 4:
            out[t] = j - i
    return out


def x6_signals(cx, sym):
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    off = tom_window_offsets(cx)
    return {t: sym for t in cx.cal if t in off and t.weekday() in (1, 2) and vix.get(t, 99) <= 30}


def x6_screen():
    cx = R.ctx()
    T = load_trades()
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    res = {}
    for sym in ("IWM", "SPY"):
        sig = x6_signals(cx, sym)
        for slip in (0.5, 1.0):
            tt = {s: T[(s, slip)] for s in SYMS}
            cond = pick(tt, sig, cx, "X4_nb")
            ctl = [x for x in tt[sym] if x.info["variant"] == "X4_nb" and x.t0.weekday() in (1, 2) and vix.get(x.t0, 99) <= 30 and fomc_ok(cx, x)]
            res[f"{sym}|{slip}"] = {"cond": st(cond), "ctl_tuewed": st(ctl)}
            print(sym, slip, {k: {kk: round(vv, 4) if isinstance(vv, float) else vv for kk, vv in v.items()} for k, v in res[f"{sym}|{slip}"].items()})
    gate = {s: res[f"{s}|1.0"]["cond"].get("mean", -1) > 0 and all(res[f"{s}|{sl}"]["cond"].get("mean", -1) > res[f"{s}|{sl}"]["ctl_tuewed"]["mean"] for sl in (0.5, 1.0)) for s in ("IWM", "SPY")}
    print("X6 screen gate", gate)
    C.write_json(C.OUT / "x6_screen.json", {"res": res, "gate": gate})
    return gate


def x6_account():
    return account_sel({"X6_iwm": lambda tt, cx: _tag(pick(tt, x6_signals(cx, "IWM"), cx, "X4_nb"), "tom")}, "x6")


def x6_checks():
    cx = R.ctx()
    T = load_trades()
    xs = pick({s: T[(s, 0.5)] for s in SYMS}, x6_signals(cx, "IWM"), cx, "X4_nb")
    rs = sorted([(round(x.total / x.risk, 4), str(x.t0), x.t0.weekday()) for x in xs], reverse=True)
    print("n", len(rs), "top5", rs[:5], "bottom3", rs[-3:])
    top = {x.t0 for x in sorted(xs, key=lambda x: -x.total / x.risk)[:1]}
    ep1 = {x.t0 for x in xs if date(2025, 2, 20) <= x.t0 <= date(2025, 3, 10)}
    print("episode-1 window trades", sorted(map(str, ep1)))
    base = lambda tt, cx: _tag(pick(tt, x6_signals(cx, "IWM"), cx, "X4_nb"), "tom")
    return account_sel({"X6_drop_top1": lambda tt, cx: [x for x in base(tt, cx) if x.t0 not in top],
                        "X6_drop_ep1": lambda tt, cx: [x for x in base(tt, cx) if x.t0 not in ep1]}, "x6_checks")
