"""U 口径下 362 / 364 / 366 行的逐笔（非账户）证据：call 价差 / 铁鹰、EEM / SLV / XLE / GLD / TLT 周末、周末日历 / 对角。

问题：这几行原来就是逐格 / 逐笔证据（g13 / g14 / g15 / g24），不是账户结论。U 对它们的改动只有：开仓门槛带补 2023-06-14 的 FOMC、
slip 口径取 {0.5, 1.0}（U 的两档）、周五流带 ts < 1。这里按这些重算，并加"随机期望的个数"作对照。
方法
  格子 = 开仓星期 × H × Δ × 宽度，持有到期（周五开 H ≥ 2 另报周一收盘平），VIX ≤ 30，周五 ts < 1，h ≥ 2 避开（补日历的）FOMC。
  稳健 = P0 > 0 且 DEV > 0 且 IS t > 2 且 P0 笔数 ≥ 30（ETF 与 call 都用这条，与原 g14 / g15 一致；n 门槛 10 → 30 更严，另报原 10）。
  随机期望：每格减去自身均值后 bootstrap 重抽 30 次，数同一判据下通过的格子数（零假设下"白捡"的个数）。
  铁鹰 = 同日同到期同 Δ / 宽度的 call 价差 + put 价差，最大亏损 = max(两边宽) × 100 + 两边开仓现金流，逐笔 ror。
  日历 / 对角 = g24 的做法（卖次日到期、买更晚到期保护，短腿到期日平长腿），slip 0.5 / 1.0。
输出 out/u2_i1_pt_cells.csv、out/u2_i1_pt_summary.csv、out/u2_i1_pt_ic.csv、out/u2_i1_pt_cal.csv。
用法：python -B u2_i1_pt.py cells | ic | cal
"""
from __future__ import annotations

import pickle
import sys
from datetime import date

import numpy as np
import polars as pl

import common as C
import u2_i1_lib as L

sys.path.insert(0, str(C.OPT))
import g_lib  # noqa: E402

OPT_OUT = C.OPT / "out"
P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)
FOMC = L.LIB.FOMC_PATCHED
SIG = L.LIB._sig()
SLIPS = (0.5, 1.0)


def seg(t):
    return "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def ok(p):
    s = SIG.get(p["t0"])
    if s is None or (s["vix"] or 99) > 30:
        return False
    if p["wd"] == 4 and not (s["ts"] is not None and s["ts"] < 1.0):
        return False
    if p["H"] >= 2 and any(p["t0"] < d <= p["E"] for d in FOMC):
        return False
    return True


def ror_hold(p, slip):
    c0 = p["m"][0] + slip * p["h"][0]
    if c0 >= 0:
        return None
    return (p["final"] - c0 - p["fee"]) / (abs(p["Ks"] - p["Kl"]) * 100 + c0)


def ror_k1(p, slip):
    c0 = p["m"][0] + slip * p["h"][0]
    if c0 >= 0 or len(p["m"]) < 2:
        return None
    return (p["m"][1] - slip * p["h"][1] - c0 - 2 * p["fee"]) / (abs(p["Ks"] - p["Kl"]) * 100 + c0)


def stat(v):
    """v = [(t0, r)] -> dict(n, mean, P0, DEV, REP, t_is, P0_n)。"""
    s = np.array([seg(t) for t, _ in v])
    r = np.array([x for _, x in v])
    isr = r[s != "REP"]
    out = dict(n=len(r), mean=float(r.mean()), worst=float(r.min()),
               t_is=float(isr.mean() / isr.std(ddof=1) * np.sqrt(len(isr))) if len(isr) > 5 and isr.std() > 0 else np.nan)
    for g in ("P0", "DEV", "REP"):
        x = r[s == g]
        out[g], out[g + "_n"] = (float(x.mean()) if len(x) else np.nan), len(x)
    return out


def robust(c, n0=30, strict=False):
    """P0 > 0（该标的 P0 段没有数据时不要求）且 DEV > 0 且 IS t > 2，IS 笔数 ≥ n0；strict = 原 g14 判据（P0 笔数 ≥ 10 且 P0 > 0）。"""
    if strict:
        return (c["P0"] > 0) and (c["DEV"] > 0) and (c["t_is"] > 2) and (c["P0_n"] >= 10)
    return (c["P0"] > 0 or c["P0_n"] == 0) and (c["DEV"] > 0) and (c["t_is"] > 2) and (c["P0_n"] + c["DEV_n"] >= n0)


def null_count(vs, rng, B=30, n0=30, strict=False):
    """零假设：每格去均值后有放回重抽，同一判据通过的格子数的均值。"""
    tot = []
    for _ in range(B):
        k = 0
        for v in vs:
            ts = [t for t, _ in v]
            r = np.array([x for _, x in v])
            r0 = r - r.mean()
            idx = rng.integers(0, len(r), len(r))
            if robust(stat(list(zip(ts, r0[idx]))), n0, strict):
                k += 1
        tot.append(k)
    return float(np.mean(tot))


def cell_sets():
    """{(来源, 标的, 方向): [(key, [(t0, p)])]}"""
    out = {}
    for sym in ("EEM", "SLV", "XLE", "GLD", "TLT"):
        rows = pickle.loads((OPT_OUT / f"g01_{sym}.pkl").read_bytes())
        out[("etf", sym, "P")] = rows
    for sym in ("IWM", "SPY", "QQQ"):
        out[("call", sym, "C")] = pickle.loads((OPT_OUT / f"g13_{sym}.pkl").read_bytes())
    return out


def main_cells():
    rng = np.random.default_rng(0)
    cells, summ = [], []
    for (kind, sym, right), rows in cell_sets().items():
        by = {}
        for p in rows:
            if p["H"] not in (1, 2, 3, 5) and kind == "call":
                continue
            if ok(p):
                by.setdefault((p["wd"], p["H"], p["delta"], p["width"]), []).append(p)
        for slip in SLIPS:
            exits = [("hold", ror_hold)] + ([("mon_close", ror_k1)] if kind == "etf" else [])
            for ex, f in exits:
                vs, keys = [], []
                for (wd, H, dl, w), ps in by.items():
                    if ex == "mon_close" and not (wd == 4 and H >= 2):
                        continue
                    v = [(p["t0"], f(p, slip)) for p in ps]
                    v = [x for x in v if x[1] is not None]
                    if len(v) < 30:
                        continue
                    vs.append(v)
                    keys.append((wd, H, dl, w))
                st = [stat(v) for v in vs]
                for k, s in zip(keys, st):
                    cells.append(dict(kind=kind, sym=sym, right=right, slip=slip, exit=ex, wd=k[0], H=k[1], delta=k[2], width=k[3], **s))
                rb = [s for s in st if robust(s)]
                rb10 = [s for s in st if robust(s, 10, True)]
                summ.append(dict(kind=kind, sym=sym, slip=slip, exit=ex, n_cells=len(st), mean_med=float(np.median([s["mean"] for s in st])),
                                 n_robust=len(rb), n_robust_strict=len(rb10), null_robust=null_count(vs, rng), null_strict=null_count(vs, rng, strict=True),
                                 rep_pos=int(sum(s["REP"] > 0 for s in rb)), rep_pos_strict=int(sum(s["REP"] > 0 for s in rb10)),
                                 rep_med=float(np.median([s["REP"] for s in rb])) if rb else np.nan,
                                 rep_med_strict=float(np.median([s["REP"] for s in rb10])) if rb10 else np.nan,
                                 pos_share=float(np.mean([s["mean"] > 0 for s in st]))))
    pl.DataFrame(cells).write_csv(C.OUT / "u2_i1_pt_cells.csv")
    d = pl.DataFrame(summ)
    d.write_csv(C.OUT / "u2_i1_pt_summary.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(250)
    print(d.with_columns(pl.col(pl.Float64).round(4)))


def main_ic():
    rows = []
    calls = {s: {(p["t0"], p["wd"], p["H"], p["delta"], p["width"]): p
                 for p in pickle.loads((OPT_OUT / f"g13_{s}.pkl").read_bytes())} for s in ("IWM", "SPY")}
    for sym in ("IWM", "SPY"):
        puts = {(t0, k[0], k[1], k[2], k[3]): p for k, d in L.TR.panel(sym).items() for t0, p in d.items()}
        for key, pc in calls[sym].items():
            pp = puts.get(key)
            if pp is None or pp["E"] != pc["E"] or not ok(pc):
                continue
            t0, wd, H, dl, w = key
            if (wd, H) not in ((4, 1), (0, 1), (0, 2), (3, 1)) or dl not in (0.15, 0.20, 0.30) or w not in (0.02, 0.04, 0.08):
                continue
            for slip in SLIPS:
                cp, cc = pp["m"][0] + slip * pp["h"][0], pc["m"][0] + slip * pc["h"][0]
                if cp >= 0 or cc >= 0:
                    continue
                risk = max(abs(pp["Ks"] - pp["Kl"]), abs(pc["Ks"] - pc["Kl"])) * 100 + cp + cc
                pnl = (pp["final"] - cp - pp["fee"]) + (pc["final"] - cc - pc["fee"])
                rp = (pp["final"] - cp - pp["fee"]) / (abs(pp["Ks"] - pp["Kl"]) * 100 + cp)
                rows.append(dict(sym=sym, wd=wd, H=H, delta=dl, width=w, slip=slip, t0=t0, seg=seg(t0), ror_ic=pnl / risk, ror_put=rp,
                                 ror_call_leg=(pc["final"] - cc - pc["fee"]) / (abs(pc["Ks"] - pc["Kl"]) * 100 + cc)))
    d = pl.DataFrame(rows)
    d.write_csv(C.OUT / "u2_i1_pt_ic.csv")
    g = d.group_by("sym", "wd", "H", "delta", "width", "slip").agg(
        pl.len().alias("n"), pl.col("ror_put").mean().alias("put"), pl.col("ror_call_leg").mean().alias("call_leg"),
        pl.col("ror_ic").mean().alias("ic"), pl.col("ror_ic").min().alias("ic_worst"), pl.col("ror_put").min().alias("put_worst"),
        pl.col("ror_ic").filter(pl.col("seg") == "REP").mean().alias("ic_REP"), pl.col("ror_put").filter(pl.col("seg") == "REP").mean().alias("put_REP")
    ).sort("sym", "wd", "H", "delta", "width", "slip")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250)
    print(g.filter(pl.col("slip") == 0.5).with_columns(pl.col(pl.Float64).round(4)))
    print("IC > put 的格子占比（slip 0.5 / 1.0）：", {s: float((g.filter(pl.col("slip") == s)["ic"] > g.filter(pl.col("slip") == s)["put"]).mean()) for s in SLIPS})
    print("call 腿平均 ror 中位（slip 0.5 / 1.0）：", {s: float(g.filter(pl.col("slip") == s)["call_leg"].median()) for s in SLIPS})


def main_cal():
    from bt import Leg
    from books import book
    from strategy import normal_gap
    rows = []
    b = book("IWM", 50)
    for slip in SLIPS:
        b.slip = slip
        for wd in (4, 0):
            for i, t in enumerate(b.dates[:-4]):
                if t.weekday() != wd:
                    continue
                s = SIG.get(t)
                if s is None or (s["vix"] or 99) > 30 or (wd == 4 and not (s["ts"] and s["ts"] < 1.0)):
                    continue
                E1 = b.dates[i + 1]
                if (E1 - t).days > normal_gap(wd, 1) or E1 not in b.settle:
                    continue
                listed = set(b.by_date[t]["expiration"].unique().to_list())
                if E1 not in listed:
                    continue
                sh = b.by_delta(t, E1, "P", -0.20)
                if sh is None or not np.isfinite(sh["F"]):
                    continue
                K, F = sh["strike"], sh["F"]
                for lag in (1, 2):
                    E2 = b.dates[i + 1 + lag] if i + 1 + lag < len(b.dates) else None
                    if E2 is None or E2 not in listed:
                        continue
                    for off in (0.0, 0.01, 0.02):
                        lg = b.by_strike(t, E2, "P", K - off * F)
                        if lg is None:
                            continue
                        tr = b.open(t, [Leg(E1, "P", K, -1), Leg(E2, "P", lg["strike"], 1)], risk="debit")
                        if tr is None:
                            continue
                        P = b.path(tr)
                        if P["final"] is None:
                            continue
                        x = b.realize(tr, P)
                        rows.append(dict(slip=slip, wd=wd, t0=t, seg=seg(t), kind=f"cal +{lag}d long-{off:.0%}", risk=tr.cost0, pnl=x.total,
                                         move=b.settle[E1] / F - 1))
                for w in (0.04, 0.08):
                    lw = b.by_strike(t, E1, "P", K - w * F)
                    if lw is not None and lw["strike"] < K:
                        tr = b.open(t, [Leg(E1, "P", K, -1), Leg(E1, "P", lw["strike"], 1)])
                        if tr is not None and tr.cost0 < 0:
                            x = b.realize(tr, b.path(tr))
                            rows.append(dict(slip=slip, wd=wd, t0=t, seg=seg(t), kind=f"vertical w{w:.0%}", risk=tr.risk, pnl=x.total,
                                             move=b.settle[E1] / F - 1))
    d = pl.DataFrame(rows).with_columns((pl.col("pnl") / pl.col("risk")).alias("ror"))
    d.write_csv(C.OUT / "u2_i1_pt_cal.csv")
    g = d.group_by("slip", "wd", "kind").agg(
        pl.len().alias("n"), pl.col("risk").median().alias("risk_med"), pl.col("pnl").mean().alias("pnl_mean"), pl.col("ror").mean().alias("ror"),
        pl.col("ror").min().alias("worst"), *[pl.col("ror").filter(pl.col("seg") == s).mean().alias(s) for s in ("P0", "DEV", "REP")]
    ).sort("slip", "wd", "kind")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(250)
    print(g.with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    {"cells": main_cells, "ic": main_ic, "cal": main_cal}[sys.argv[1]]()
